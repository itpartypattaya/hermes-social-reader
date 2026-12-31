"""The reader process (entry.py): the actions it registers and the User-Agent it sends.

Requirements:
- The reader registers exactly the actions of the gate's table, so the gate and the reader cannot drift
  apart; every argument list the gate builds is accepted by the reader's own parser.
- Requests name this plugin in the User-Agent, not research-sources: complaints about traffic must reach
  this plugin's repository. FxTwitter, LinkedIn and Arctic Shift requests carry it.
- The plugin version is the same in plugin.json, SKILL.md and the User-Agent.
"""

import json
import re
from pathlib import Path

import pytest

from rsrc import http
from rsrc.channels.x import x_helpers
from socialreader import entry, gate

ROOT = Path(__file__).resolve().parent.parent

SAMPLES = {  # the gate's argv for each action, with every flag it allows
    ("hn", "search"): ["hn", "search", "--since", "2026-01-01", "--until", "2026-02-01", "--sort", "date",
                       "--limit", "5", "--", "-ai"],
    ("hn", "read"): ["hn", "read", "--comments", "3", "--", "8863"],
    ("x", "read"): ["x", "read", "--", "20", "21"],
    ("x", "thread"): ["x", "thread", "--", "20"],
    ("x", "replies"): ["x", "replies", "--rank", "recency", "--limit", "3", "--", "20"],
    ("reddit", "read"): ["reddit", "read", "--comments", "5", "--", "abc123"],
    ("reddit", "list"): ["reddit", "list", "--limit", "5", "--since", "2026-12-01", "--", "python"],
    ("appstore", "search"): ["appstore", "search", "--country", "th", "--limit", "3", "--", "Grab"],
    ("appstore", "read"): ["appstore", "read", "--country", "th", "--limit", "3", "--sort", "helpful",
                           "--max-requests", "4", "--", "324715238"],
    ("linkedin", "read"): ["linkedin", "read", "--", "https://www.linkedin.com/posts/a_b-activity-7000000000000000000-x"],
    ("youtube", "search"): ["youtube", "search", "--limit", "2", "--", "python"],
    ("youtube", "comments"): ["youtube", "comments", "--limit", "5", "--replies", "1", "--sort", "new", "--",
                              "dQw4w9WgXcQ"],
    ("bluesky", "read"): ["bluesky", "read", "--replies", "5", "--", "at://bsky.app/app.bsky.feed.post/3abc"],
    ("bluesky", "feed"): ["bluesky", "feed", "--limit", "5", "--", "bsky.app"],
    ("telegram", "read"): ["telegram", "read", "--limit", "5", "--before", "441", "--", "telegram"],
    ("telegram", "search"): ["telegram", "search", "--limit", "5", "--", "telegram", "-stories"],
    ("telegram", "comments"): ["telegram", "comments", "--limit", "5", "--", "https://t.me/telegram/460?comment=7"],
    ("habr", "read"): ["habr", "read", "--limit", "5", "--replies", "2", "--sort", "new", "--", "1120336"],
    ("habr", "list"): ["habr", "list", "--limit", "5", "--lang", "en", "--", "hub:python"],
    ("reddit", "search"): ["reddit", "search", "--sort", "comments", "--period", "all", "--limit", "5", "--", "-ai"],
    ("youtube", "transcript"): ["youtube", "transcript", "--lang", "ru", "--", "dQw4w9WgXcQ"],
    ("tiktok", "search"): ["tiktok", "search", "--period", "6months", "--sort", "new", "--limit", "5", "--", "-ai"],
    ("tiktok", "list"): ["tiktok", "list", "--limit", "5", "--", "@example"],
    ("tiktok", "read"): ["tiktok", "read", "--comments", "5", "--", "tiktok.com/@example/video/7000000000000000001"],
    ("tiktok", "transcript"): ["tiktok", "transcript", "--", "tiktok.com/@example/video/7000000000000000001"],
}


def registered():
    parser = entry.build_parser()
    pairs = set()
    for channel, sub in entry._children(parser).items():
        pairs.update((channel, action) for action in entry._children(sub))
    return pairs


def test_the_reader_registers_exactly_the_gate_table():
    assert registered() == set(gate.ACTIONS)


@pytest.mark.parametrize("action", sorted(gate.ACTIONS))
def test_every_argument_list_the_gate_builds_is_accepted_by_the_reader(action):
    args = gate.build_parser().parse_args(SAMPLES[action])
    rebuilt = gate.rebuild(args)
    for extra in ([], ["--brief"], ["--fields", "id,text"]):
        argv = SAMPLES[action][:2] + extra + SAMPLES[action][2:]
        parsed = entry.build_parser().parse_args(gate.rebuild(gate.build_parser().parse_args(argv)))
        assert parsed.run is not None
    parsed = entry.build_parser().parse_args(rebuilt)
    assert (parsed.channel, parsed.action) == action


@pytest.mark.parametrize("action, expected", [
    (("habr", "read"), {"target": "1120336", "limit": 5, "replies": 2, "sort": "new"}),
    (("habr", "list"), {"target": "hub:python", "limit": 5, "lang": "en"}),
])
def test_the_gate_passes_every_habr_value_to_the_reader(action, expected):
    parsed = entry.build_parser().parse_args(gate.rebuild(gate.build_parser().parse_args(SAMPLES[action])))
    assert {key: getattr(parsed, key) for key in expected} == expected


def test_a_dash_value_after_the_separator_stays_the_query():
    args = entry.build_parser().parse_args(["hn", "search", "--limit", "5", "--", "-ai"])
    assert args.query == "-ai" and args.limit == 5


@pytest.mark.parametrize("argv", [["x", "search", "q"], ["x", "timeline", "jack"],
                                  ["reddit", "top"], ["tiktok", "comments", "q"], ["youtube", "read", "abc"], ["linkedin", "profile", "u"],
                                  ["x", "read", "20", "--backend", "x-graphql"], ["check", "hn"]])
def test_the_reader_refuses_actions_outside_the_plugin(argv, capsys):
    code = entry.main(argv, entry.Context(environ={}, transport=lambda *a: pytest.fail("request made")))
    result = json.loads(capsys.readouterr().out)
    assert code == 2 and result["error"]["code"] == "usage"


def capture_single_hop(monkeypatch):
    seen = []

    def fake(method, url, headers, body, *, limit=None):
        seen.append((url, dict(headers or {})))
        return 404, {}, b"{}"

    monkeypatch.setattr(http, "single_hop_response", fake)
    return seen


def test_own_user_agent_on_linkedin(monkeypatch, capsys):
    seen = capture_single_hop(monkeypatch)
    url = "https://www.linkedin.com/posts/someone_title-activity-7000000000000000000-abcd"
    entry.main(["linkedin", "read", url], entry.Context(environ={}))
    assert seen and all(h.get("User-Agent") == x_helpers.USER_AGENT for _, h in seen)
    assert all(k.lower() != "user-agent" or k == "User-Agent" for _, h in seen for k in h)


def test_own_user_agent_on_arctic_shift(monkeypatch, capsys):
    seen = capture_single_hop(monkeypatch)
    entry.main(["reddit", "read", "abc123"], entry.Context(environ={}, sleep=lambda s: None))
    assert seen and seen[0][0].startswith("https://arctic-shift.photon-reddit.com/")
    assert all(h.get("User-Agent") == x_helpers.USER_AGENT for _, h in seen)


def test_own_user_agent_on_fxtwitter(capsys):
    agents = []

    def transport(method, url, headers, body):
        agents.append(headers.get("user-agent"))
        return 404, b"{}"

    entry.main(["x", "thread", "20"], entry.Context(environ={}, transport=transport, sleep=lambda s: None))
    assert agents and set(agents) == {x_helpers.USER_AGENT}


def test_version_is_the_same_everywhere():
    manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
    skill = (ROOT / "skills" / "social-reader" / "SKILL.md").read_text(encoding="utf-8")
    assert re.search(r"^version: (\S+)$", skill, re.M)[1] == manifest["version"] == x_helpers.VERSION
    assert x_helpers.USER_AGENT.startswith(f"hermes-social-reader/{manifest['version']} ")
