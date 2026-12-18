"""The weekly canary (tools/canary.py): when it opens, comments on and closes issues. No network.

Requirements:
- A source counts as broken only after two failures in a row: one failure followed by a passing retry opens
  no issue (a one-off hiccup must not wake anyone).
- Two failures open one issue per source; a source that keeps failing gets a comment on its open issue, never a
  second issue.
- A passing source whose issue is open gets a "recovered" comment and the issue is closed.
- An answer that is "ok" but holds the wrong post is a failure: the canary checks content, not only status.
- LinkedIn and YouTube are not checked (GitHub's runners get the login wall and the bot check there).
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import canary  # noqa: E402

CONTROL = {c.channel: c for c in canary.CONTROLS}


def envelope(channel, items, ok=True, error=None):
    return {"ok": ok, "channel": channel, "action": "read", "items": items, "meta": {}, "error": error}


def good(channel):
    c = CONTROL[channel]
    item = {"id": c.expect_id, "text": f"... {c.expect_text} ..." if c.expect_text else "a post"}
    if channel == "appstore":  # the app among other search results, not first
        return 0, envelope(channel, [{"id": "111", "text": "x"}, item])
    return 0, envelope(channel, [item])


def refused(channel):
    return 1, envelope(channel, [], ok=False, error={"code": "rate_limited", "message": "HTTP 429"})


class FakeReader:
    """Answers per channel from a queue of results; records every argument list it got."""

    def __init__(self, answers):
        self.answers = {ch: list(queue) for ch, queue in answers.items()}
        self.calls = []

    def __call__(self, argv):
        self.calls.append(tuple(argv))
        channel = argv[0]
        queue = self.answers.get(channel) or [good(channel)]
        return queue.pop(0) if len(queue) > 1 else queue[0]


class FakeGh:
    """The `gh` CLI with a list of issues in memory."""

    def __init__(self, issues=()):
        self.issues = [dict(i) for i in issues]
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        verb = args[:2]
        if verb == ["issue", "list"]:
            return json.dumps([{"number": i["number"], "title": i["title"]} for i in self.issues if i["open"]])
        if verb == ["issue", "create"]:
            title = args[args.index("--title") + 1]
            self.issues.append({"number": 100 + len(self.issues), "title": title, "open": True, "comments": []})
        elif verb == ["issue", "comment"]:
            self.find(int(args[2]))["comments"].append(args[args.index("--body") + 1])
        elif verb == ["issue", "close"]:
            self.find(int(args[2]))["open"] = False
        return ""

    def find(self, number):
        return next(i for i in self.issues if i["number"] == number)

    def verbs(self):
        return [" ".join(call[:2]) for call in self.calls if call[:2] != ["issue", "list"]]


def run(answers, issues=(), environ=None):
    reader, gh, sleeps = FakeReader(answers), FakeGh(issues), []
    code = canary.main([], read=reader, sleep=sleeps.append, issues=canary.Issues(run=gh, repo="o/r"),
                       environ=environ or {})
    return code, reader, gh, sleeps


def open_issue(channel, number=7):
    return {"number": number, "title": canary.issue_title(channel), "open": True, "comments": []}


def test_all_sources_answer_no_issue_no_pause():
    code, reader, gh, sleeps = run({})
    assert code == 0 and sleeps == [] and gh.verbs() == []
    assert len(reader.calls) == len(canary.CONTROLS)


def test_one_failure_then_a_passing_retry_opens_no_issue():
    code, reader, gh, sleeps = run({"x": [refused("x"), good("x")]})
    assert code == 0
    assert sleeps == [300]  # the default pause, five minutes
    assert [c[0] for c in reader.calls].count("x") == 2
    assert gh.verbs() == []


def test_two_failures_open_an_issue_for_that_source():
    code, reader, gh, sleeps = run({"reddit": [refused("reddit"), refused("reddit")]})
    assert code == 1
    assert gh.verbs() == ["issue create"]
    (issue,) = gh.issues
    assert issue["title"] == "canary: reddit failing"
    body = gh.calls[-1][gh.calls[-1].index("--body") + 1]
    assert "rate_limited" in body and "attempt 2" in body


def test_two_failures_with_the_issue_open_comment_instead_of_a_second_issue():
    code, reader, gh, sleeps = run({"hn": [refused("hn"), refused("hn")]}, issues=[open_issue("hn")])
    assert code == 1
    assert gh.verbs() == ["issue comment"]
    assert len(gh.issues) == 1 and gh.issues[0]["open"] and len(gh.issues[0]["comments"]) == 1


def test_a_pass_with_the_issue_open_comments_recovered_and_closes_it():
    code, reader, gh, sleeps = run({}, issues=[open_issue("appstore", 12)])
    assert code == 0
    assert gh.verbs() == ["issue comment", "issue close"]
    assert gh.issues[0]["open"] is False
    assert "Recovered" in gh.issues[0]["comments"][0]


def test_an_open_issue_of_another_title_is_left_alone():
    other = {"number": 3, "title": "canary: hn failing (old)", "open": True, "comments": []}
    code, reader, gh, sleeps = run({}, issues=[other])
    assert gh.verbs() == [] and other in gh.issues


def test_an_ok_answer_with_the_wrong_post_is_a_failure():
    wrong = (0, envelope("hn", [{"id": "8864", "text": "another story"}]))
    code, reader, gh, sleeps = run({"hn": [wrong, wrong]})
    assert code == 1 and gh.verbs() == ["issue create"]
    assert "8863" in gh.calls[-1][gh.calls[-1].index("--body") + 1]


def test_the_right_id_without_the_expected_text_is_a_failure():
    c = CONTROL["x"]
    assert c.expect_text
    attempt = canary.judge(c, 0, envelope("x", [{"id": c.expect_id, "text": "a different post"}]))
    assert not attempt.ok and "text" in attempt.reason


def test_ids_are_compared_exactly():
    c = CONTROL["reddit"]
    assert c.expect_id == "t3_z1c9z"
    assert not canary.judge(c, 0, envelope("reddit", [{"id": "z1c9z", "text": ""}])).ok
    assert not canary.judge(c, 0, envelope("reddit", [{"id": "t3_z1c9z0", "text": ""}])).ok
    assert canary.judge(c, 0, envelope("reddit", [{"id": "t3_z1c9z", "text": ""}])).ok


def test_no_envelope_or_an_error_envelope_is_a_failure():
    c = CONTROL["hn"]
    assert not canary.judge(c, None, None).ok
    assert not canary.judge(c, 1, None).ok
    assert not canary.judge(c, 1, refused("hn")[1]).ok
    item = good("hn")[1]["items"]
    assert not canary.judge(c, 66, envelope("hn", item)).ok  # an exit code other than 0 is not a pass


def test_the_controls_ask_the_gate_for_the_known_posts():
    assert {c.channel for c in canary.CONTROLS} == {"hn", "appstore", "x", "reddit"}
    assert CONTROL["hn"].argv == ("hn", "read", "8863", "--comments", "0") and CONTROL["hn"].expect_id == "8863"
    assert CONTROL["appstore"].argv == ("appstore", "search", "Wikipedia", "--limit", "5")
    assert CONTROL["appstore"].expect_id == "324715238"
    assert CONTROL["x"].argv == ("x", "read", "20") and CONTROL["x"].expect_id == "20"
    assert CONTROL["x"].expect_text == "just setting up my twttr"
    assert CONTROL["reddit"].argv == ("reddit", "read", "z1c9z", "--comments", "0")


def test_linkedin_and_youtube_are_not_checked():
    code, reader, gh, sleeps = run({})
    asked = {call[0] for call in reader.calls}
    assert "linkedin" not in asked and "youtube" not in asked
    assert not {"linkedin", "youtube"} & {c.channel for c in canary.CONTROLS}


def test_every_control_argv_passes_the_gate_parser():
    from socialreader import gate  # on sys.path through conftest.py
    for c in canary.CONTROLS:
        args = gate.build_parser().parse_args(list(c.argv))
        assert (args.channel, args.action) in gate.ACTIONS


def test_dry_run_calls_no_gh_and_still_reports_the_failure(capsys):
    def gh(args):
        raise AssertionError(f"gh called in dry run: {args}")
    reader = FakeReader({"x": [refused("x"), refused("x")]})
    code = canary.main(["--dry-run", "--pause-minutes", "1"], read=reader, sleep=lambda s: None,
                       issues=canary.Issues(run=gh), environ={})
    assert code == 1
    assert "would create: canary: x failing" in capsys.readouterr().out


def test_the_issue_body_links_the_run_when_actions_says_where():
    env = {"GITHUB_SERVER_URL": "srv", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "42"}
    code, reader, gh, sleeps = run({"x": [refused("x"), refused("x")]}, environ=env)
    assert "srv/o/r/actions/runs/42" in gh.calls[-1][gh.calls[-1].index("--body") + 1]


def test_gh_is_called_with_the_repository_and_without_a_shell():
    gh = FakeGh([open_issue("x", 5)])
    issues = canary.Issues(run=gh, repo="o/r")
    assert issues.open_issues() == {"canary: x failing": 5}
    issues.apply(canary.Action("close", "canary: x failing", 5))
    assert gh.calls[0][:2] == ["issue", "list"] and "--repo" in gh.calls[0]
    assert gh.calls[1] == ["issue", "close", "5", "--repo", "o/r"]


def test_each_attempt_gets_its_own_state_directory(monkeypatch):
    # A refused first attempt pauses the source in the gate's state; a shared state would fail the retry on
    # that pause without asking the source again.
    homes = []

    def fake_run(cmd, env, **kwargs):
        homes.append(env["HERMES_HOME"])
        assert "GH_TOKEN" not in env and kwargs.get("stdin") is canary.subprocess.DEVNULL

        class Done:
            returncode = 0
            stdout = json.dumps(envelope("hn", [{"id": "8863"}])).encode()
        return Done()

    monkeypatch.setattr(canary.subprocess, "run", fake_run)
    monkeypatch.setenv("GH_TOKEN", "t")
    canary.read(("hn", "read", "8863"))
    canary.read(("hn", "read", "8863"))
    assert len(homes) == 2 and homes[0] != homes[1]


def test_a_single_failure_without_a_retry_yet_decides_nothing():
    """One failed attempt is not yet a failing source: only two in a row open an issue."""
    one = {"hn": [canary.Attempt(ok=False, reason="network_error")]}
    assert canary.verdict(one["hn"]) == "unknown"
    assert canary.decide(one, {}) == []
