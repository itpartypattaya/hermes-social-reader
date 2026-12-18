"""Weekly live check: do the sources still answer as the plugin expects? Opens one GitHub issue per broken source.

Runs real requests through the gate (skills/social-reader/scripts/read.py), the way the agent does, against
posts that have not changed for years. A control fails only when it fails twice in a row: the first attempt,
a pause, then a second attempt. Then the source's issue gets a comment (or is opened); a control that passes
while its issue is open comments "recovered" and closes it.

    python tools/canary.py                      check, then open, comment or close issues with `gh`
    python tools/canary.py --dry-run            check and print what would be done; `gh` is not called
    python tools/canary.py --pause-minutes 1    shorter pause before the second attempt

Not checked here: LinkedIn and YouTube. From GitHub's runners LinkedIn shows its login wall and YouTube its bot
check to most requests, so a red result would say nothing about the plugin (false alarms).
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READ_PY = ROOT / "skills" / "social-reader" / "scripts" / "read.py"
READ_TIMEOUT = 240  # the gate stops its reader after 150 s; this is for the gate itself


@dataclass(frozen=True)
class Control:
    channel: str
    argv: tuple
    expect_id: str
    expect_text: str = ""  # a phrase the item's text must contain, when set


# The controls, each in one place: the argument list and what the answer must hold.
HN_ITEM = "8863"                 # the Dropbox launch post (2007)
APPSTORE_APP = "324715238"       # the Wikipedia app
X_POST = "20"                    # the first public post on X (2006)
X_TEXT = "just setting up my twttr"
REDDIT_POST = "t3_z1c9z"         # the 2012 AMA; read.py takes the bare id, the item id carries the t3_ prefix

CONTROLS = (
    Control("hn", ("hn", "read", HN_ITEM, "--comments", "0"), HN_ITEM),
    Control("appstore", ("appstore", "search", "Wikipedia", "--limit", "5"), APPSTORE_APP),
    Control("x", ("x", "read", X_POST), X_POST, X_TEXT),
    Control("reddit", ("reddit", "read", REDDIT_POST.removeprefix("t3_"), "--comments", "0"), REDDIT_POST),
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


def issue_title(channel) -> str:
    return f"canary: {channel} failing"


# --- pure logic ------------------------------------------------------------------------------

def judge(control, code, result) -> Attempt:
    """One attempt from the gate's exit code and envelope (None when there was no envelope)."""
    if result is None:
        return Attempt(False, f"no JSON envelope (exit code {code})")
    if not result.get("ok") or code != 0:
        err = result.get("error") or {}
        return Attempt(False, f"exit code {code}, error {err.get('code')}: {err.get('message')}"[:500])
    items = [item for item in result.get("items") or [] if isinstance(item, dict)]
    match = [item for item in items if str(item.get("id")) == control.expect_id]
    if not match:
        got = ", ".join(str(item.get("id")) for item in items[:10]) or "no items"
        return Attempt(False, f"item {control.expect_id} not in the answer (ids: {got})")
    if control.expect_text and not any(control.expect_text in (item.get("text") or "") for item in match):
        return Attempt(False, f"item {control.expect_id} lacks the text {control.expect_text!r}")
    return Attempt(True)


def verdict(attempts) -> str:
    """"pass", "fail" (the last two attempts failed) or "unknown" (one failed attempt, no retry yet)."""
    if attempts and attempts[-1].ok:
        return "pass"
    if len(attempts) >= 2 and not attempts[-2].ok:
        return "fail"
    return "unknown"


def decide(attempts_by_channel, open_issues, run_url="") -> list:
    """The issue actions for one run. open_issues: {title: number} of the open issues."""
    where = f"\n\nRun: {run_url}" if run_url else ""
    actions = []
    for channel, attempts in attempts_by_channel.items():
        title = issue_title(channel)
        number = open_issues.get(title)
        state = verdict(attempts)
        if state == "fail":
            lines = "\n".join(f"- attempt {n}: {a.reason}" for n, a in enumerate(attempts, 1))
            body = f"The `{channel}` control failed {len(attempts)} times in a row.\n\n{lines}{where}"
            actions.append(Action("comment", title, number, body) if number else Action("create", title, 0, body))
        elif state == "pass" and number:
            actions.append(Action("comment", title, number, f"Recovered: the `{channel}` control passes again.{where}"))
            actions.append(Action("close", title, number))
    return actions


# --- side effects ----------------------------------------------------------------------------

def read(argv):
    """(exit code, envelope or None) of one gate run, with a fresh state directory of its own.

    Fresh per attempt: a refused first attempt pauses the source in the gate's state, and a shared state
    would make the second attempt fail on that pause instead of asking the source again.
    """
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    with tempfile.TemporaryDirectory(prefix="social-reader-canary-") as home:
        env["HERMES_HOME"] = home
        try:
            done = subprocess.run([sys.executable, str(READ_PY), *argv], env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=READ_TIMEOUT, check=False)
        except subprocess.TimeoutExpired:
            return None, None
    try:
        result = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError, UnicodeError):
        return done.returncode, None
    return done.returncode, result if isinstance(result, dict) else None


def run_controls(controls, read=read, sleep=time.sleep, pause_seconds=300) -> dict:
    """{channel: [Attempt, ...]}: every control once, then one pause, then the failed ones again."""
    attempts = {}
    for control in controls:
        attempts[control.channel] = [judge(control, *read(control.argv))]
    failed = [c for c in controls if not attempts[c.channel][0].ok]
    if failed:
        sleep(pause_seconds)
        for control in failed:
            attempts[control.channel].append(judge(control, *read(control.argv)))
    return attempts


def gh_run(args) -> str:
    done = subprocess.run(["gh", *args], stdin=subprocess.DEVNULL, capture_output=True, check=True,
                          encoding="utf-8")
    return done.stdout


class Issues:
    """The repository's issues through the `gh` CLI. `run` takes gh's arguments and returns its stdout."""

    def __init__(self, run=gh_run, repo=""):
        self.run = run
        self.repo = ["--repo", repo] if repo else []

    def open_issues(self) -> dict:
        # The open list, filtered here by exact title: the search index lags behind a just-created issue.
        out = self.run(["issue", "list", *self.repo, "--state", "open", "--limit", "500", "--json", "number,title"])
        return {issue["title"]: issue["number"] for issue in json.loads(out or "[]")}

    def apply(self, action) -> None:
        if action.kind == "create":
            self.run(["issue", "create", *self.repo, "--title", action.title, "--body", action.body])
        elif action.kind == "comment":
            self.run(["issue", "comment", str(action.number), *self.repo, "--body", action.body])
        elif action.kind == "close":
            self.run(["issue", "close", str(action.number), *self.repo])
        else:
            raise ValueError(f"unknown action {action.kind!r}")


def run_url(environ) -> str:
    keys = ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    if not all(environ.get(k) for k in keys):
        return ""
    return f"{environ['GITHUB_SERVER_URL']}/{environ['GITHUB_REPOSITORY']}/actions/runs/{environ['GITHUB_RUN_ID']}"


def main(argv=None, *, read=read, sleep=time.sleep, issues=None, environ=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="check only; print the issue actions, call no gh")
    parser.add_argument("--pause-minutes", type=float, default=5, help="pause before the second attempt (5)")
    args = parser.parse_args(argv)
    environ = os.environ if environ is None else environ

    attempts = run_controls(CONTROLS, read=read, sleep=sleep, pause_seconds=args.pause_minutes * 60)
    for channel, tries in attempts.items():
        print(f"{channel}: {verdict(tries)}" + "".join(f"\n  attempt {n}: {a.reason or 'ok'}"
                                                         for n, a in enumerate(tries, 1)))
    failing = [channel for channel, tries in attempts.items() if verdict(tries) == "fail"]

    if args.dry_run:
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
