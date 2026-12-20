"""Weekly live check: do the sources still answer as the plugin expects? Opens one GitHub issue per broken control.

Runs real requests through the gate (skills/social-reader/scripts/read.py), the way the agent does, against
posts that have not changed for years. A control fails only when it fails twice in a row: the first attempt,
a pause, then a second attempt. Then the control's issue (label `canary`) gets a comment, or is opened; a
control that passes while its issue is open comments "recovered" and closes it.

    python tools/canary.py                      check; in GitHub Actions also open, comment or close issues
    python tools/canary.py --dry-run            check and print what would be done; `gh` is not called
    python tools/canary.py --issues             outside Actions: act on the issues too (needs `gh auth`)
    python tools/canary.py --pause-minutes 1    shorter pause before the second attempt

Outside GitHub Actions the default is --dry-run, so a local run does not open real issues.

X has two controls. `fxtwitter` reads post 20 through the gate and passes only when FxTwitter itself served
it: the gate falls back to X's embed endpoint and to vxtwitter, which would hide a broken FxTwitter. `vxtwitter`
asks vxtwitter directly, because the gate never picks it while FxTwitter works.

Not checked here: LinkedIn and YouTube. From GitHub's runners LinkedIn shows its login wall and YouTube its bot
check to most requests, so a red result would say nothing about the plugin (false alarms).
"""

import argparse
import http.client
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READ_PY = ROOT / "skills" / "social-reader" / "scripts" / "read.py"
VERSION = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
USER_AGENT = f"hermes-social-reader/{VERSION} (+github.com/itpartypattaya/hermes-social-reader)"
LABEL = "canary"
PAUSE_MINUTES = 5
# The gate stops its reader after 150 s (settings "timeout_seconds"); this leaves time for the gate itself.
GATE_TIMEOUT = 180
# Reddit: when Arctic Shift times out, the gate waits 20 s and runs the reader once more: 150 + 20 + 150 s.
REDDIT_TIMEOUT = 360
FETCH_TIMEOUT = 30
# Each attempt gets a fresh HERMES_HOME with these settings: the whole answer on stdout, never in a file.
GATE_SETTINGS = {"inline_limit_bytes": 10_000_000}
# Worst case, every control timing out twice: 2 × (6 × 180 + 2 × 360 + 30) + 300 s pause = 3960 s = 66 min,
# plus about 3 min for setup and gh; canary.yml gives the job 75 minutes (tests/test_canary.py checks the sum).


@dataclass(frozen=True)
class Control:
    name: str                # names the control's issue
    expect_id: str           # the item that must be in the answer; "" for a list of fresh posts (see below)
    argv: tuple = ()         # the gate's arguments, or
    url: str = ""            # a direct request, for a route the gate does not pick on its own
    expect_text: str = ""    # a phrase the item's text must contain, when set
    expect_source: str = ""  # the route that must have served the item, when set
    min_items: int = 1       # items the answer must hold (Reddit: the post and at least one comment)
    timeout: int = GATE_TIMEOUT
    # A list without a fixed post (expect_id ""): every item's id starts with this, its url contains url_part,
    # and the answer names this backend.
    id_prefix: str = ""
    url_part: str = ""
    expect_backend: str = ""
    expect_comment: str = ""  # an item after the first must be a real comment, its link with this part


# The controls, each in one place: the argument list and what the answer must hold.
HN_ITEM = "8863"                 # the Dropbox launch post (2007)
APPSTORE_APP = "324715238"       # the Wikipedia app
X_POST = "20"                    # the first public post on X (2006)
X_TEXT = "just setting up my twttr"
REDDIT_POST = "t3_z1c9z"         # the 2012 AMA; read.py takes the bare id, the item id carries the t3_ prefix
BLUESKY_POST = "3l6oveex3ii2l"   # the official account's pinned welcome post
BLUESKY_ID = f"at://did:plc:z72i7hdynmk6r22z27h6tvur/app.bsky.feed.post/{BLUESKY_POST}"
TELEGRAM_POST = "telegram/460"   # the official channel's post on 13 years of Telegram features (2026-08-26)
TELEGRAM_TALK = "tginfo/3500"    # an old post of a big channel with 150 comments; if it is deleted, take another
REDDIT_LIST = "python"           # steady and mid-size; AskReddit-size lists time out more often
HABR_ARTICLE = "1120336"         # a company blog's article with comments (2026-12-18), small enough to read fast
HABR_URL = f"https://habr.com/ru/companies/yandex/articles/{HABR_ARTICLE}/"

CONTROLS = (
    Control("hn", HN_ITEM, argv=("hn", "read", HN_ITEM, "--comments", "0")),
    Control("appstore", APPSTORE_APP, argv=("appstore", "search", "Wikipedia", "--limit", "5")),
    Control("fxtwitter", X_POST, argv=("x", "read", X_POST), expect_text=X_TEXT, expect_source="fxtwitter"),
    Control("vxtwitter", X_POST, url=f"https://api.vxtwitter.com/i/status/{X_POST}", expect_text=X_TEXT,
            timeout=FETCH_TIMEOUT),
    # A huge thread on purpose: its comments come through the archive's comment search (the tree times out).
    Control("reddit", REDDIT_POST, argv=("reddit", "read", REDDIT_POST.removeprefix("t3_"), "--comments", "3"),
            min_items=2, timeout=REDDIT_TIMEOUT),
    Control("bluesky", BLUESKY_ID, argv=("bluesky", "read", f"at://bsky.app/app.bsky.feed.post/{BLUESKY_POST}",
                                         "--replies", "0")),
    Control("telegram", TELEGRAM_POST, argv=("telegram", "read", f"https://t.me/{TELEGRAM_POST}"),
            expect_text="13 years of Telegram features"),
    Control("telegram_comments", TELEGRAM_TALK, argv=("telegram", "comments", f"https://t.me/{TELEGRAM_TALK}",
                                                      "--limit", "5"), min_items=2, expect_comment="?comment="),
    # The article and at least one comment: both come from the article's public page.
    Control("habr", HABR_ARTICLE, argv=("habr", "read", HABR_URL, "--limit", "1", "--replies", "0"),
            expect_text="Cache", min_items=2, expect_comment="#comment_"),
    # Fresh posts, so no fixed one: posts of this subreddit, from the archive (the gate retries its timeout).
    Control("reddit_list", "", argv=("reddit", "list", REDDIT_LIST, "--limit", "5"), id_prefix="t3_",
            url_part=f"/r/{REDDIT_LIST}/", expect_backend="arctic-shift", timeout=REDDIT_TIMEOUT),
)


@dataclass(frozen=True)
class Attempt:
    ok: bool
    reason: str = ""


@dataclass(frozen=True)
class Action:
    kind: str           # "create", "comment" or "close"
    title: str
    number: int = 0     # the issue, for "comment" and "close"
    body: str = ""


def issue_title(name) -> str:
    return f"canary: {name} failing"


# --- pure logic ------------------------------------------------------------------------------

def judge(control, code, result) -> Attempt:
    """One attempt from the exit code and envelope (None when there was no envelope)."""
    if result is None:
        return Attempt(False, f"no JSON envelope (exit code {code})")
    if not result.get("ok") or code != 0:
        err = result.get("error") or {}
        return Attempt(False, f"exit code {code}, error {err.get('code')}: {err.get('message')}"[:500])
    items = [item for item in result.get("items") or [] if isinstance(item, dict)]
    if not control.expect_id:
        return _judge_list(control, result, items)
    match = [item for item in items if str(item.get("id")) == control.expect_id]
    if not match:
        got = ", ".join(str(item.get("id")) for item in items[:10]) or "no items"
        return Attempt(False, f"item {control.expect_id} not in the answer (ids: {got})")
    if len(items) < control.min_items:
        return Attempt(False, f"{len(items)} item(s), expected at least {control.min_items}")
    if control.expect_text and not any(control.expect_text in (item.get("text") or "") for item in match):
        return Attempt(False, f"item {control.expect_id} lacks the text {control.expect_text!r}")
    if control.expect_source and not any(item.get("source") == control.expect_source for item in match):
        routes = ", ".join(sorted({str(item.get("source")) for item in match}))
        return Attempt(False, f"item {control.expect_id} served by {routes}, not {control.expect_source}")
    if control.expect_comment and not any(
            item.get("id") and str(item["id"]) != control.expect_id
            and (item.get("raw") or {}).get("kind") == "comment"
            and isinstance(item.get("text"), str) and item["text"].strip()
            and control.expect_comment in str(item.get("url")) and control.expect_id in str(item.get("url"))
            for item in items[1:]):
        return Attempt(False, f"no comment with its own id, text and {control.expect_comment} link after the first item")
    return Attempt(True)


def _judge_list(control, result, items) -> Attempt:
    if len(items) < control.min_items:
        return Attempt(False, f"{len(items)} item(s), expected at least {control.min_items}")
    if control.expect_backend and result.get("backend") != control.expect_backend:
        return Attempt(False, f"served by {result.get('backend')}, not {control.expect_backend}")
    for item in items:
        id_, url = str(item.get("id")), str(item.get("url") or "")
        if not id_.startswith(control.id_prefix):
            return Attempt(False, f"item {id_} is not a {control.id_prefix} record")
        if control.url_part and control.url_part.lower() not in url.lower():
            return Attempt(False, f"item {id_} is from elsewhere: {url}"[:500])
    return Attempt(True)


def verdict(attempts) -> str:
    """"pass", "fail" (the last two attempts failed) or "unknown" (one failed attempt, no retry yet)."""
    if attempts and attempts[-1].ok:
        return "pass"
    if len(attempts) >= 2 and not attempts[-2].ok:
        return "fail"
    return "unknown"


def decide(attempts_by_name, open_issues, run_url="") -> list:
    """The issue actions for one run. open_issues: {title: number} of the open `canary` issues."""
    where = f"\n\nRun: {run_url}" if run_url else ""
    actions = []
    for name, attempts in attempts_by_name.items():
        title = issue_title(name)
        number = open_issues.get(title)
        state = verdict(attempts)
        if state == "fail":
            lines = "\n".join(f"- attempt {n}: {a.reason}" for n, a in enumerate(attempts, 1))
            body = f"The `{name}` control failed {len(attempts)} times in a row.\n\n{lines}{where}"
            actions.append(Action("comment", title, number, body) if number else Action("create", title, 0, body))
        elif state == "pass" and number:
            actions.append(Action("comment", title, number, f"Recovered: the `{name}` control passes again.{where}"))
            actions.append(Action("close", title, number))
    return actions


# --- side effects ----------------------------------------------------------------------------

def read(argv, timeout):
    """(exit code, envelope or None) of one gate run, with a fresh state directory of its own.

    Fresh per attempt: a refused first attempt pauses the source in the gate's state, and a shared state
    would make the second attempt fail on that pause instead of asking the source again. An answer the gate
    still saved to a file is read from that file here, before the directory is removed.
    """
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    with tempfile.TemporaryDirectory(prefix="social-reader-canary-") as home:
        env["HERMES_HOME"] = home
        (Path(home) / "hermes-social-reader.json").write_text(json.dumps(GATE_SETTINGS), encoding="utf-8")
        try:
            done = subprocess.run([sys.executable, str(READ_PY), *argv], env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return None, None
        try:
            result = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
        except (ValueError, IndexError, UnicodeError):
            return done.returncode, None
        if not isinstance(result, dict):
            return done.returncode, None
        saved = (result.get("meta") or {}).get("output_file")
        if saved:
            try:
                result = json.loads(Path(saved).read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                return done.returncode, {"ok": False, "error": {"code": "canary", "message":
                                         f"the answer file {saved} is unreadable ({type(e).__name__})"}}
    return done.returncode, result if isinstance(result, dict) else None


def fetch(url, timeout):
    """(exit code, envelope) of one direct request to vxtwitter, in the gate's envelope shape."""
    def failed(code, message):
        return 1, {"ok": False, "items": [], "error": {"code": code, "message": message}}
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(2_000_000)
    except urllib.error.HTTPError as e:
        return failed("rate_limited" if e.code == 429 else "upstream_error", f"HTTP {e.code}")
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:  # incl. a body cut mid-transfer
        return failed("network_error", str(e)[:300])
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError):
        return failed("upstream_error", "non-JSON response")
    if not isinstance(data, dict):
        return failed("upstream_error", "the JSON is not an object")
    text = data.get("text") if isinstance(data.get("text"), str) else ""
    return 0, {"ok": True, "items": [{"id": str(data.get("tweetID")), "text": text, "source": "vxtwitter"}],
               "error": None}


def run_controls(controls, read=read, fetch=fetch, sleep=time.sleep, pause_seconds=PAUSE_MINUTES * 60) -> dict:
    """{name: [Attempt, ...]}: every control once, then one pause, then the failed ones again."""
    def attempt(control):
        answer = fetch(control.url, control.timeout) if control.url else read(control.argv, control.timeout)
        return judge(control, *answer)

    attempts = {control.name: [attempt(control)] for control in controls}
    failed = [c for c in controls if not attempts[c.name][0].ok]
    if failed:
        sleep(pause_seconds)
        for control in failed:
            attempts[control.name].append(attempt(control))
    return attempts


def gh_run(args) -> str:
    done = subprocess.run(["gh", *args], stdin=subprocess.DEVNULL, capture_output=True, check=True,
                          encoding="utf-8")
    return done.stdout


class Issues:
    """The repository's `canary` issues through the `gh` CLI. `run` takes gh's arguments and returns its stdout."""

    def __init__(self, run=gh_run, repo=""):
        self.run = run
        self.repo = ["--repo", repo] if repo else []
        self.label_ready = False

    def open_issues(self) -> dict:
        """{title: number} of the open issues with the label; the oldest (lowest number) where titles repeat.

        Filtered here by exact title; the label filter lists through the issues API, not the search index,
        which lags behind a just-created issue.
        """
        out = self.run(["issue", "list", *self.repo, "--state", "open", "--label", LABEL, "--limit", "1000",
                        "--json", "number,title"])
        found = {}
        for issue in json.loads(out or "[]"):
            title, number = issue["title"], issue["number"]
            found[title] = min(number, found.get(title, number))
        return found

    def apply(self, action) -> None:
        if action.kind == "create":
            self.ensure_label()
            self.run(["issue", "create", *self.repo, "--title", action.title, "--body", action.body,
                      "--label", LABEL])
        elif action.kind == "comment":
            self.run(["issue", "comment", str(action.number), *self.repo, "--body", action.body])
        elif action.kind == "close":
            self.run(["issue", "close", str(action.number), *self.repo])
        else:
            raise ValueError(f"unknown action {action.kind!r}")

    def ensure_label(self) -> None:
        """Create the label once per run; a failure here is not fatal (it usually exists already)."""
        if self.label_ready:
            return
        self.label_ready = True
        try:
            self.run(["label", "create", LABEL, *self.repo, "--force", "--color", "d93f0b",
                      "--description", "Opened by the weekly live check (tools/canary.py)"])
        except (subprocess.CalledProcessError, OSError) as e:
            print(f"label {LABEL!r} not created ({type(e).__name__}); the issue create will tell", file=sys.stderr)


def run_url(environ) -> str:
    keys = ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    if not all(environ.get(k) for k in keys):
        return ""
    return f"{environ['GITHUB_SERVER_URL']}/{environ['GITHUB_REPOSITORY']}/actions/runs/{environ['GITHUB_RUN_ID']}"


def main(argv=None, *, read=read, fetch=fetch, sleep=time.sleep, issues=None, environ=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="check only; print the issue actions, call no gh "
                                                             "(the default outside GitHub Actions)")
    mode.add_argument("--issues", action="store_true", help="act on the issues outside GitHub Actions too")
    parser.add_argument("--pause-minutes", type=float, default=PAUSE_MINUTES,
                        help=f"pause before the second attempt ({PAUSE_MINUTES})")
    args = parser.parse_args(argv)
    environ = os.environ if environ is None else environ
    dry_run = args.dry_run or not (args.issues or environ.get("GITHUB_ACTIONS") == "true")

    attempts = run_controls(CONTROLS, read=read, fetch=fetch, sleep=sleep, pause_seconds=args.pause_minutes * 60)
    for name, tries in attempts.items():
        print(f"{name}: {verdict(tries)}" + "".join(f"\n  attempt {n}: {a.reason or 'ok'}"
                                                      for n, a in enumerate(tries, 1)))
    failing = [name for name, tries in attempts.items() if verdict(tries) == "fail"]

    if dry_run:
        for action in decide(attempts, {}):
            print(f"would {action.kind}: {action.title}")
        return 1 if failing else 0
    issues = issues or Issues(repo=environ.get("GITHUB_REPOSITORY", ""))
    for action in decide(attempts, issues.open_issues(), run_url(environ)):
        print(f"{action.kind}: {action.title}" + (f" (#{action.number})" if action.number else ""))
        issues.apply(action)
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
