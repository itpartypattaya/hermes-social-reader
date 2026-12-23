"""The weekly canary (tools/canary.py): when it opens, comments on and closes issues. No network.

Requirements:
- A source counts as broken only after two failures in a row: one failure followed by a passing retry opens
  no issue (a one-off hiccup must not wake anyone).
- Two failures open one issue per control; a control that keeps failing gets a comment on its open issue, never
  a second issue.
- A passing control whose issue is open gets a "recovered" comment and the issue is closed.
- An answer that is "ok" but holds the wrong post is a failure: the canary checks content, not only status.
- A large answer, which the gate saves to a file and leaves out of stdout, is judged by that file: the gate is
  told not to save answers to files, and a saved one is read before the canary removes the state directory.
- The X control passes only when FxTwitter itself served the post: a post served by a fallback route (X's embed
  endpoint, vxtwitter) would hide a broken FxTwitter, so it fails the "fxtwitter" control and names the route.
- vxtwitter, the gate's last route for X, has its own control: the gate never picks it while FxTwitter works,
  so the canary asks it directly, with the plugin's User-Agent.
- Issues carry the `canary` label; only labelled issues are commented on or closed. Two open issues with one
  title: the oldest is used, no third is opened.
- Every control has time for its two attempts and the pause inside the job's timeout, so a run where every
  source hangs still gets to open its issues. Reddit's control waits for the gate's own Reddit retry.
- Outside GitHub Actions the canary only reports (no `gh`) unless asked with --issues: a local run must not
  open real issues.
- LinkedIn and YouTube are not checked (GitHub's runners get the login wall and the bot check there).
- 1.1 sources each have a control: Bluesky (a fixed post of the official account, no replies), Telegram (a fixed
  post of the official channel through its embed page) and `reddit list` of a steady mid-size subreddit. A list
  of fresh posts has no fixed post to look for, so it passes only when it holds posts (`t3_` IDs) of that
  subreddit, served by the archive.
"""

import copy
import http.client
import json
import re
import subprocess
import sys
import urllib.error
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import canary  # noqa: E402

CONTROL = {c.name: c for c in canary.CONTROLS}
BY_TARGET = {(c.argv or c.url): c.name for c in canary.CONTROLS}
ACTIONS_ENV = {"GITHUB_ACTIONS": "true"}


def envelope(channel, items, ok=True, error=None):
    return {"ok": ok, "channel": channel, "action": "read", "items": items, "meta": {}, "error": error}


def good(name):
    c = CONTROL[name]
    item = {"id": c.expect_id, "text": f"... {c.expect_text} ..." if c.expect_text else "a post"}
    if c.expect_source:
        item["source"] = c.expect_source
    if name == "appstore":  # the app among other search results, not first
        return 0, envelope(name, [{"id": "111", "text": "x"}, item])
    if name == "reddit":  # a real thread read: the post, then its comments
        return 0, envelope(name, [item, {"id": "t1_c1", "text": "a comment"}])
    if name == "habr":  # the article, then a comment
        return 0, envelope(name, [item, HABR_COMMENT])
    if name == "telegram_comments":  # the post, then a comment
        return 0, envelope("telegram", [item, TELEGRAM_COMMENT])
    if name == "reddit_list":  # fresh posts of the subreddit, from the archive
        return 0, {**envelope("reddit", [listed("1abc"), listed("1abd")]), "backend": "arctic-shift"}
    return 0, envelope(name, [item])


HABR_COMMENT = {"id": "30762144", "text": "a comment", "raw": {"kind": "comment"},
                "url": "https://habr.com/ru/companies/yandex/articles/1120336/comments/#comment_30762144"}


TELEGRAM_COMMENT = {"id": "tginfo/3500?comment=7", "text": "a comment", "raw": {"kind": "comment"},
                    "url": "https://t.me/tginfo/3500?comment=7"}


def listed(id_, sub="Python"):
    return {"id": f"t3_{id_}", "url": f"https://www.reddit.com/r/{sub}/comments/{id_}/", "text": "a post"}


def refused(name):
    return 1, envelope(name, [], ok=False, error={"code": "rate_limited", "message": "HTTP 429"})


def served_by(source):
    c = CONTROL["fxtwitter"]
    return 0, envelope("x", [{"id": c.expect_id, "text": c.expect_text, "source": source}])


class FakeReader:
    """Answers per control from a queue of results; serves both the gate (argv) and direct requests (url)."""

    def __init__(self, answers):
        self.answers = {name: list(queue) for name, queue in answers.items()}
        self.calls = []  # (control name, argv or url, timeout)

    def __call__(self, target, timeout):
        name = BY_TARGET[tuple(target) if isinstance(target, (list, tuple)) else target]
        self.calls.append((name, target, timeout))
        queue = self.answers.get(name) or [good(name)]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def names(self):
        return [call[0] for call in self.calls]


class FakeGh:
    """The `gh` CLI with labelled issues in memory, listed in the order they were added."""

    def __init__(self, issues=(), label_fails=False):
        self.issues = [{"labels": ["canary"], "comments": [], **copy.deepcopy(i)} for i in issues]
        self.calls = []
        self.label_fails = label_fails

    def __call__(self, args):
        self.calls.append(list(args))
        verb = args[:2]
        if verb == ["issue", "list"]:
            label = args[args.index("--label") + 1] if "--label" in args else None
            return json.dumps([{"number": i["number"], "title": i["title"]} for i in self.issues
                               if i["open"] and (label is None or label in i["labels"])])
        if verb == ["label", "create"]:
            if self.label_fails:
                raise subprocess.CalledProcessError(1, ["gh", *args])
        elif verb == ["issue", "create"]:
            title = args[args.index("--title") + 1]
            labels = [args[n + 1] for n, a in enumerate(args) if a == "--label"]
            self.issues.append({"number": 100 + len(self.issues), "title": title, "open": True, "comments": [],
                                "labels": labels})
        elif verb == ["issue", "comment"]:
            self.find(int(args[2]))["comments"].append(args[args.index("--body") + 1])
        elif verb == ["issue", "close"]:
            self.find(int(args[2]))["open"] = False
        return ""

    def find(self, number):
        return next(i for i in self.issues if i["number"] == number)

    def verbs(self):
        return [" ".join(call[:2]) for call in self.calls if call[:2] not in (["issue", "list"], ["label", "create"])]


def run(answers, issues=(), environ=None, argv=(), gh=None):
    reader, gh, sleeps = FakeReader(answers), gh or FakeGh(issues), []
    code = canary.main(list(argv), read=reader, fetch=reader, sleep=sleeps.append,
                       issues=canary.Issues(run=gh, repo="o/r"),
                       environ=ACTIONS_ENV if environ is None else environ)
    return code, reader, gh, sleeps


def open_issue(name, number=7, labels=("canary",)):
    return {"number": number, "title": canary.issue_title(name), "open": True, "comments": [],
            "labels": list(labels)}


def body_of(call):
    return call[call.index("--body") + 1]


# --- issues --------------------------------------------------------------------------------------

def test_all_sources_answer_no_issue_no_pause():
    code, reader, gh, sleeps = run({})
    assert code == 0 and sleeps == [] and gh.verbs() == []
    assert sorted(reader.names()) == sorted(CONTROL)


def test_one_failure_then_a_passing_retry_opens_no_issue():
    code, reader, gh, sleeps = run({"fxtwitter": [refused("fxtwitter"), good("fxtwitter")]})
    assert code == 0
    assert sleeps == [300]  # the default pause, five minutes
    assert reader.names().count("fxtwitter") == 2
    assert gh.verbs() == []


def test_two_failures_open_a_labelled_issue_for_that_source():
    code, reader, gh, sleeps = run({"reddit": [refused("reddit"), refused("reddit")]})
    assert code == 1
    assert gh.verbs() == ["issue create"]
    (issue,) = gh.issues
    assert issue["title"] == "canary: reddit failing" and issue["labels"] == ["canary"]
    body = body_of(gh.calls[-1])
    assert "rate_limited" in body and "attempt 2" in body


def test_the_label_is_created_once_and_its_failure_does_not_stop_the_issue():
    gh = FakeGh(label_fails=True)
    code, reader, gh, sleeps = run({"reddit": [refused("reddit")] * 2, "hn": [refused("hn")] * 2}, gh=gh)
    assert code == 1
    assert [c[:2] for c in gh.calls].count(["label", "create"]) == 1
    assert gh.verbs() == ["issue create", "issue create"]
    assert all(i["labels"] == ["canary"] for i in gh.issues)


def test_two_failures_with_the_issue_open_comment_instead_of_a_second_issue():
    code, reader, gh, sleeps = run({"hn": [refused("hn"), refused("hn")]}, issues=[open_issue("hn")])
    assert code == 1
    assert gh.verbs() == ["issue comment"]
    assert len(gh.issues) == 1 and gh.issues[0]["open"] and len(gh.issues[0]["comments"]) == 1


def test_two_open_issues_of_one_title_the_oldest_gets_the_comment():
    issues = [open_issue("hn", 7), open_issue("hn", 9)]
    for listed in (issues, issues[::-1]):  # whatever order gh lists them in
        code, reader, gh, sleeps = run({"hn": [refused("hn")] * 2}, issues=listed)
        assert gh.verbs() == ["issue comment"] and len(gh.issues) == 2
        assert len(gh.find(7)["comments"]) == 1 and gh.find(9)["comments"] == []


def test_a_pass_with_the_issue_open_comments_recovered_and_closes_it():
    code, reader, gh, sleeps = run({}, issues=[open_issue("appstore", 12)])
    assert code == 0
    assert gh.verbs() == ["issue comment", "issue close"]
    assert gh.issues[0]["open"] is False
    assert "Recovered" in gh.issues[0]["comments"][0]


def test_an_issue_without_the_label_is_never_commented_on_or_closed():
    unlabelled = open_issue("hn", 3, labels=())
    code, reader, gh, sleeps = run({}, issues=[unlabelled])
    assert gh.verbs() == [] and gh.find(3)["open"]
    code, reader, gh, sleeps = run({"hn": [refused("hn")] * 2}, issues=[unlabelled])
    assert gh.verbs() == ["issue create"] and gh.find(3)["comments"] == []


def test_the_open_list_asks_for_the_label_and_enough_issues():
    gh = FakeGh()
    canary.Issues(run=gh, repo="o/r").open_issues()
    (call,) = gh.calls
    assert call[call.index("--label") + 1] == "canary"
    assert int(call[call.index("--limit") + 1]) >= 1000


def test_an_open_issue_of_another_title_is_left_alone():
    other = {"number": 3, "title": "canary: hn failing (old)", "open": True}
    code, reader, gh, sleeps = run({}, issues=[other])
    assert gh.verbs() == [] and gh.find(3)["open"]


# --- judging an answer ----------------------------------------------------------------------------

def test_an_ok_answer_with_the_wrong_post_is_a_failure():
    wrong = (0, envelope("hn", [{"id": "8864", "text": "another story"}]))
    code, reader, gh, sleeps = run({"hn": [wrong, wrong]})
    assert code == 1 and gh.verbs() == ["issue create"]
    assert "8863" in body_of(gh.calls[-1])


def test_the_right_id_without_the_expected_text_is_a_failure():
    c = CONTROL["fxtwitter"]
    assert c.expect_text
    attempt = canary.judge(c, 0, envelope("x", [{"id": c.expect_id, "text": "a different post",
                                                  "source": "fxtwitter"}]))
    assert not attempt.ok and "text" in attempt.reason


def test_the_x_post_served_by_a_fallback_route_fails_the_fxtwitter_control():
    c = CONTROL["fxtwitter"]
    for source in ("syndication", "vxtwitter"):
        attempt = canary.judge(c, *served_by(source))
        assert not attempt.ok and f"served by {source}" in attempt.reason
    assert canary.judge(c, *served_by("fxtwitter")).ok
    code, reader, gh, sleeps = run({"fxtwitter": [served_by("vxtwitter")] * 2})
    assert code == 1 and gh.issues[0]["title"] == "canary: fxtwitter failing"
    assert "served by vxtwitter" in body_of(gh.calls[-1])


def test_ids_are_compared_exactly():
    c = CONTROL["reddit"]
    assert c.expect_id == "t3_z1c9z"
    comment = {"id": "t1_c1", "text": "c"}  # the Reddit control also needs a comment (min_items)
    assert not canary.judge(c, 0, envelope("reddit", [{"id": "z1c9z", "text": ""}, comment])).ok
    assert not canary.judge(c, 0, envelope("reddit", [{"id": "t3_z1c9z0", "text": ""}, comment])).ok
    assert canary.judge(c, 0, envelope("reddit", [{"id": "t3_z1c9z", "text": ""}, comment])).ok


def test_no_envelope_or_an_error_envelope_is_a_failure():
    c = CONTROL["hn"]
    assert not canary.judge(c, None, None).ok
    assert not canary.judge(c, 1, None).ok
    assert not canary.judge(c, 1, refused("hn")[1]).ok
    item = good("hn")[1]["items"]
    assert not canary.judge(c, 66, envelope("hn", item)).ok  # an exit code other than 0 is not a pass


# --- the controls ---------------------------------------------------------------------------------

def test_the_controls_ask_for_the_known_posts():
    assert set(CONTROL) == {"hn", "appstore", "fxtwitter", "vxtwitter", "reddit", "bluesky", "telegram",
                            "telegram_comments", "reddit_list", "habr"}
    assert CONTROL["hn"].argv == ("hn", "read", "8863", "--comments", "0") and CONTROL["hn"].expect_id == "8863"
    assert CONTROL["appstore"].argv == ("appstore", "search", "Wikipedia", "--limit", "5")
    assert CONTROL["appstore"].expect_id == "324715238"
    fx, vx = CONTROL["fxtwitter"], CONTROL["vxtwitter"]
    assert fx.argv == ("x", "read", "20") and fx.expect_id == "20" and fx.expect_source == "fxtwitter"
    assert fx.expect_text == vx.expect_text == "just setting up my twttr"
    assert vx.url == "https://api.vxtwitter.com/i/status/20" and vx.argv == () and vx.expect_id == "20"
    assert CONTROL["reddit"].argv == ("reddit", "read", "z1c9z", "--comments", "3")
    bsky = CONTROL["bluesky"]
    assert bsky.argv == ("bluesky", "read", "at://bsky.app/app.bsky.feed.post/3l6oveex3ii2l", "--replies", "0")
    assert bsky.expect_id == "at://did:plc:z72i7hdynmk6r22z27h6tvur/app.bsky.feed.post/3l6oveex3ii2l"
    tg = CONTROL["telegram"]
    assert tg.argv == ("telegram", "read", "https://t.me/telegram/460") and tg.expect_id == "telegram/460"
    assert tg.expect_text == "13 years of Telegram features"
    talk = CONTROL["telegram_comments"]
    assert talk.argv == ("telegram", "comments", "https://t.me/tginfo/3500", "--limit", "5")
    assert talk.expect_id == "tginfo/3500" and talk.min_items == 2
    habr = CONTROL["habr"]
    assert habr.argv == ("habr", "read", "https://habr.com/ru/companies/yandex/articles/1120336/", "--limit", "1",
                         "--replies", "0")
    assert habr.expect_id == "1120336" and habr.min_items == 2 and habr.expect_text == "Cache"
    listing = CONTROL["reddit_list"]
    assert listing.argv == ("reddit", "list", "python", "--limit", "5") and listing.expect_id == ""
    assert listing.timeout == canary.REDDIT_TIMEOUT  # the gate retries an archive timeout here too


def test_the_habr_article_without_a_comment_is_a_failure():
    c = CONTROL["habr"]
    attempt = canary.judge(c, 0, envelope("habr", [{"id": c.expect_id, "text": "... Cache ..."}]))
    assert not attempt.ok and "at least 2" in attempt.reason


@pytest.mark.parametrize("second", [
    {},                                                   # an empty item
    {"id": "1120336", "text": "... Cache ...", "raw": {"kind": "article"}},  # the article again
    {**HABR_COMMENT, "text": None},                       # a comment without text
    {**HABR_COMMENT, "raw": {"kind": "article"}},         # not a comment
    {**HABR_COMMENT, "url": "https://habr.com/ru/articles/1120336/"},  # no comment link
])
def test_the_habr_control_needs_a_real_comment(second):
    c = CONTROL["habr"]
    attempt = canary.judge(c, 0, envelope("habr", [{"id": c.expect_id, "text": "... Cache ..."}, second]))
    assert not attempt.ok and "comment" in attempt.reason


def test_the_habr_control_passes_with_a_real_comment():
    c = CONTROL["habr"]
    assert canary.judge(c, 0, envelope("habr", [{"id": c.expect_id, "text": "... Cache ..."}, HABR_COMMENT])).ok


@pytest.mark.parametrize("second", [
    {},                                                         # an empty item
    {"id": "tginfo/3500", "text": "a post", "raw": {"kind": "post"}},  # the post again
    {**TELEGRAM_COMMENT, "text": ""},                           # a comment without text
    {**TELEGRAM_COMMENT, "raw": {"kind": "post"}},              # not a comment
    {**TELEGRAM_COMMENT, "url": "https://t.me/tginfo/3500"},    # no comment link
    {**TELEGRAM_COMMENT, "url": "https://t.me/tginfo/9?comment=7"},  # a comment under another post
    {**TELEGRAM_COMMENT, "id": None},                           # no id of its own
])
def test_the_telegram_comments_control_needs_a_real_comment(second):
    c = CONTROL["telegram_comments"]
    attempt = canary.judge(c, 0, envelope("telegram", [{"id": c.expect_id, "text": "a post"}, second]))
    assert not attempt.ok and "comment" in attempt.reason
    assert canary.judge(c, 0, envelope("telegram", [{"id": c.expect_id, "text": "a post"}, TELEGRAM_COMMENT])).ok


def test_a_run_by_hand_only_checks_unless_told_otherwise_and_the_weekly_run_acts():
    text = (ROOT / ".github" / "workflows" / "canary.yml").read_text(encoding="utf-8")
    dispatch = text[text.index("workflow_dispatch:"):text.index("permissions:")]
    assert "dry_run:" in dispatch and "type: boolean" in dispatch and "default: true" in dispatch
    assert "DRY_RUN: ${{ inputs.dry_run && '--dry-run' || '' }}" in text
    assert re.search(r"^\s*run: python tools/canary.py \$DRY_RUN\s*$", text, re.M)


def test_linkedin_and_youtube_are_not_checked():
    code, reader, gh, sleeps = run({})
    asked = {call[1][0] for call in reader.calls if isinstance(call[1], tuple)}
    assert asked == {"hn", "appstore", "x", "reddit", "bluesky", "telegram", "habr"}
    assert not {"linkedin", "youtube"} & set(CONTROL)


def test_every_gate_control_argv_passes_the_gate_parser():
    from socialreader import gate  # on sys.path through conftest.py
    for c in canary.CONTROLS:
        if c.url:
            continue
        args = gate.build_parser().parse_args(list(c.argv))
        assert (args.channel, args.action) in gate.ACTIONS


# --- time -----------------------------------------------------------------------------------------

def test_every_control_outlasts_the_gate_and_reddit_outlasts_its_retry():
    from socialreader import gate
    reader_limit = gate.DEFAULTS["timeout_seconds"]
    for c in canary.CONTROLS:
        if not c.url:
            assert c.timeout > reader_limit, c.name
    assert CONTROL["reddit"].timeout > 2 * reader_limit + gate.REDDIT_RETRY_SECONDS


def test_two_rounds_and_the_pause_fit_in_the_job_timeout():
    text = (ROOT / ".github" / "workflows" / "canary.yml").read_text(encoding="utf-8")
    minutes = int(re.search(r"^\s*timeout-minutes:\s*(\d+)\s*$", text, re.M).group(1))
    setup_and_issues = 180  # checkout, Python, the gh calls at the end
    worst = 2 * sum(c.timeout for c in canary.CONTROLS) + canary.PAUSE_MINUTES * 60 + setup_and_issues
    assert worst <= minutes * 60, f"worst case {worst} s, job limit {minutes * 60} s"


def test_each_control_is_given_its_own_timeout():
    code, reader, gh, sleeps = run({"reddit": [refused("reddit")] * 2})
    for name, target, timeout in reader.calls:
        assert timeout == CONTROL[name].timeout


# --- the gate run ---------------------------------------------------------------------------------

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
    canary.read(("hn", "read", "8863"), 10)
    canary.read(("hn", "read", "8863"), 10)
    assert len(homes) == 2 and homes[0] != homes[1]


def gate_in_process(reader_stdout, seen):
    """subprocess.run that runs the real gate on the canary's HERMES_HOME, with a reader that prints
    reader_stdout: the envelope on stdout and any saved file are the gate's own."""
    from socialreader import gate

    def fake_run(cmd, env, **kwargs):
        home = Path(env["HERMES_HOME"])
        result, code = gate.run_action(list(cmd[2:]), env, reader=lambda argv, e, t: (0, reader_stdout),
                                       sleep=lambda s: None)
        results = home / "cache" / gate.NAME / "results"
        seen.append((home, sorted(p.name for p in results.glob("*")) if results.is_dir() else []))

        class Done:
            returncode = code
            stdout = (gate.dump(result) + "\n").encode()
        return Done()
    return fake_run


def big_hn_answer():
    comments = [{"id": str(9000 + n), "text": "c" * 900} for n in range(40)]  # far over the gate's 20 000 bytes
    reader = {"ok": True, "channel": "hn", "action": "read", "input": {}, "backend": "algolia",
              "items": [{"id": "8863", "text": "My YC app: Dropbox"}, *comments],
              "meta": {"attempts": [{"backend": "algolia", "outcome": "ok", "requests": 1, "ms": 5}]}, "error": None}
    return (json.dumps(reader) + "\n").encode()


def test_a_large_answer_comes_back_whole_on_stdout(monkeypatch):
    seen = []
    monkeypatch.setattr(canary.subprocess, "run", gate_in_process(big_hn_answer(), seen))
    code, result = canary.read(CONTROL["hn"].argv, 10)
    ((home, saved),) = seen
    assert saved == []  # the gate kept the answer on stdout: no file to read back
    assert code == 0 and len(result["items"]) == 41 and canary.judge(CONTROL["hn"], code, result).ok
    assert not home.exists()  # the state directory is removed after the run


def test_an_answer_saved_to_a_file_is_read_from_it_before_the_directory_goes(monkeypatch):
    from socialreader import gate
    seen = []
    fake = gate_in_process(big_hn_answer(), seen)

    def run_without_settings(cmd, env, **kwargs):  # as if the gate ignored the canary's inline limit
        (Path(env["HERMES_HOME"]) / f"{gate.NAME}.json").unlink(missing_ok=True)
        return fake(cmd, env, **kwargs)

    monkeypatch.setattr(canary.subprocess, "run", run_without_settings)
    code, result = canary.read(CONTROL["hn"].argv, 10)
    ((home, saved),) = seen
    assert len([n for n in saved if n.endswith(".json")]) == 1  # the gate did save this one, next to its text copy
    assert len(result["items"]) == 41 and canary.judge(CONTROL["hn"], code, result).ok
    assert not home.exists()


def test_a_saved_answer_that_cannot_be_read_is_a_failure_naming_the_file(monkeypatch):
    def fake_run(cmd, env, **kwargs):
        class Done:
            returncode = 0
            stdout = json.dumps({**envelope("hn", []), "meta": {"output_file": "/nowhere/hn.json",
                                                                "items_in_file": 3}}).encode()
        return Done()

    monkeypatch.setattr(canary.subprocess, "run", fake_run)
    attempt = canary.judge(CONTROL["hn"], *canary.read(CONTROL["hn"].argv, 10))
    assert not attempt.ok and "/nowhere/hn.json" in attempt.reason


# --- the direct vxtwitter request -----------------------------------------------------------------

class FakeResponse:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    def read(self, limit=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_urlopen(monkeypatch, answer):
    requests = []

    def urlopen(request, timeout):
        requests.append((request, timeout))
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse(answer)
    monkeypatch.setattr(canary.urllib.request, "urlopen", urlopen)
    return requests


def test_vxtwitter_answering_the_post_passes_and_is_asked_with_the_plugin_user_agent(monkeypatch):
    c = CONTROL["vxtwitter"]
    requests = fake_urlopen(monkeypatch, json.dumps({"tweetID": "20", "text": c.expect_text}).encode())
    assert canary.judge(c, *canary.fetch(c.url, 30)).ok
    ((request, timeout),) = requests
    version = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
    assert request.full_url == c.url and timeout == 30
    assert request.get_header("User-agent") == \
        f"hermes-social-reader/{version} (+github.com/itpartypattaya/hermes-social-reader)"


def test_vxtwitter_failures_are_failures(monkeypatch):
    c = CONTROL["vxtwitter"]
    cases = {
        "another post": json.dumps({"tweetID": "21", "text": c.expect_text}).encode(),
        "no text": json.dumps({"tweetID": "20", "text": "something else"}).encode(),
        "not JSON": b"<html>busy</html>",
        "a JSON list": b"[]",
        "HTTP 429": urllib.error.HTTPError(c.url, 429, "Too Many Requests", {}, None),
        "network": urllib.error.URLError("timed out"),
    }
    for case, answer in cases.items():
        fake_urlopen(monkeypatch, answer)
        assert not canary.judge(c, *canary.fetch(c.url, 30)).ok, case
    fake_urlopen(monkeypatch, cases["HTTP 429"])
    assert "429" in canary.judge(c, *canary.fetch(c.url, 30)).reason


def test_a_vxtwitter_answer_cut_mid_transfer_is_a_failed_control_not_a_crash(monkeypatch):
    c = CONTROL["vxtwitter"]

    class Cut(FakeResponse):
        def read(self, *args):
            raise http.client.IncompleteRead(b"{")
    monkeypatch.setattr(canary.urllib.request, "urlopen", lambda request, timeout: Cut(b""))
    code, answer = canary.fetch(c.url, 30)
    assert code == 1 and answer["error"]["code"] == "network_error"


# --- running it -----------------------------------------------------------------------------------

def test_dry_run_calls_no_gh_and_still_reports_the_failure(capsys):
    def gh(args):
        raise AssertionError(f"gh called in dry run: {args}")
    reader = FakeReader({"fxtwitter": [refused("fxtwitter"), refused("fxtwitter")]})
    code = canary.main(["--dry-run", "--pause-minutes", "1"], read=reader, fetch=reader, sleep=lambda s: None,
                       issues=canary.Issues(run=gh), environ=ACTIONS_ENV)
    assert code == 1
    assert "would create: canary: fxtwitter failing" in capsys.readouterr().out


def test_outside_actions_it_only_reports_unless_asked_for_issues(capsys):
    def gh(args):
        raise AssertionError(f"gh called outside Actions: {args}")
    reader = FakeReader({"hn": [refused("hn")] * 2})
    code = canary.main([], read=reader, fetch=reader, sleep=lambda s: None, issues=canary.Issues(run=gh),
                       environ={})
    assert code == 1 and "would create: canary: hn failing" in capsys.readouterr().out
    code, reader, gh, sleeps = run({"hn": [refused("hn")] * 2}, environ={}, argv=["--issues"])
    assert gh.verbs() == ["issue create"]


def test_the_issue_body_links_the_run_when_actions_says_where():
    env = {**ACTIONS_ENV, "GITHUB_SERVER_URL": "srv", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "42"}
    code, reader, gh, sleeps = run({"fxtwitter": [refused("fxtwitter")] * 2}, environ=env)
    assert "srv/o/r/actions/runs/42" in body_of(gh.calls[-1])


def test_gh_is_called_with_the_repository_and_without_a_shell():
    gh = FakeGh([open_issue("fxtwitter", 5)])
    issues = canary.Issues(run=gh, repo="o/r")
    assert issues.open_issues() == {"canary: fxtwitter failing": 5}
    issues.apply(canary.Action("close", "canary: fxtwitter failing", 5))
    assert gh.calls[0][:2] == ["issue", "list"] and "--repo" in gh.calls[0]
    assert gh.calls[1] == ["issue", "close", "5", "--repo", "o/r"]


def test_a_single_failure_without_a_retry_yet_decides_nothing():
    """One failed attempt is not yet a failing source: only two in a row open an issue."""
    one = {"hn": [canary.Attempt(ok=False, reason="network_error")]}
    assert canary.verdict(one["hn"]) == "unknown"
    assert canary.decide(one, {}) == []


# --- a list without a fixed post ----------------------------------------------------------------------------

def test_a_list_of_the_subreddits_posts_from_the_archive_passes():
    code, result = good("reddit_list")
    assert canary.judge(CONTROL["reddit_list"], code, result).ok


def test_a_list_holding_a_post_of_another_subreddit_fails():
    result = {**envelope("reddit", [listed("1abc"), listed("1abd", sub="learnpython")]), "backend": "arctic-shift"}
    attempt = canary.judge(CONTROL["reddit_list"], 0, result)
    assert not attempt.ok and "learnpython" in attempt.reason


def test_a_list_holding_something_other_than_posts_fails():
    item = {"id": "t1_c1", "url": "https://www.reddit.com/r/Python/comments/1abc/_/c1/", "text": "a comment"}
    result = {**envelope("reddit", [listed("1abc"), item]), "backend": "arctic-shift"}
    attempt = canary.judge(CONTROL["reddit_list"], 0, result)
    assert not attempt.ok and "t1_c1" in attempt.reason


def test_a_list_not_served_by_the_archive_fails():
    result = {**envelope("reddit", [listed("1abc")]), "backend": "somewhere-else"}
    attempt = canary.judge(CONTROL["reddit_list"], 0, result)
    assert not attempt.ok and "somewhere-else" in attempt.reason


def test_an_empty_list_fails():
    result = {**envelope("reddit", []), "backend": "arctic-shift"}
    assert not canary.judge(CONTROL["reddit_list"], 66, result).ok
