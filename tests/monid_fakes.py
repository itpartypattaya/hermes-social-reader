"""Stand-ins for the network of the Monid tests: the whole way from the gate to the reader runs for real, in one process;
only the two servers (Monid and the Arctic Shift archive) are played here, with answers in their recorded format."""

import contextlib
import copy
import io
import json
from pathlib import Path

from socialreader import entry, gate

FIXTURES = Path(__file__).parent / "fixtures" / "monid"
NOW = 1_800_000_000.0
KEY = "monid_live_EXAMPLEKEYexamplekey0123456789"
ARCHIVE_DOWN = (500, b"")
ARCHIVE_LIMIT = (429, b"")


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def output(name):
    return load(name)["output"]


def run_of(out, **changes):
    """A finished, free, successful run whose output is `out`."""
    return 200, {}, {**load("reddit_post"), "output": out, **changes}


def ok(name, **changes):
    """The recorded run, with fields of its output replaced."""
    return run_of({**output(name), **changes})


def nothing():
    return 404, {}, load("nothing_found")


def limit(retry_after="87"):
    return 429, {"retry-after": retry_after} if retry_after is not None else {}, load("limit_429")["body"]


def refusal(status, code=None):
    return status, {}, {"code": status, "message": "server text", "errorCode": code, "hints": {}}


class Clock:
    """Monotonic time of the reader, moved by the servers' answers."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Monid:
    """Answers with the given ones in turn: (status, headers, body), an exception, or (seconds it takes, one of those)."""

    def __init__(self, *answers, clock=None):
        self.answers, self.clock, self.calls = list(answers), clock, []
        self.unexpected = []  # checked after the call: inside it, the reader turns any exception into an error answer

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": json.loads(body), "timeout": timeout})
        if not self.answers:
            self.unexpected.append(json.loads(body))
            raise AssertionError("one request too many")
        answer = self.answers.pop(0)
        if isinstance(answer, tuple) and len(answer) == 2:
            seconds, answer = answer
            self.clock.now += min(seconds, timeout)
            if seconds > timeout:
                raise TimeoutError("timed out")
        if isinstance(answer, Exception):
            raise answer
        status, head, data = answer
        return status, head, data if isinstance(data, bytes) else json.dumps(copy.deepcopy(data)).encode()

    @property
    def paths(self):
        return [call["body"]["endpoint"].removeprefix("/free/") for call in self.calls]

    def inputs(self):
        return [call["body"]["input"]["body"] for call in self.calls]


class Archive:
    """Arctic Shift: {path: (status, body)}; a path that is not named fails the test."""

    def __init__(self, answers=None):
        self.answers, self.paths, self.unexpected = answers or {}, [], []

    def __call__(self, method, url, headers, body):
        path = url.split("/api/")[1].split("?")[0]
        self.paths.append(path)
        if path not in self.answers:
            self.unexpected.append(path)
            raise AssertionError(f"the archive was asked: {path}")
        answer = self.answers[path]
        if isinstance(answer, Exception):
            raise answer
        status, data = answer
        return status, data if isinstance(data, bytes) else json.dumps(data).encode()


def down(status_body=ARCHIVE_DOWN):
    return Archive({"posts/ids": status_body, "posts/search": status_body})


class Machine:
    """One installation: a home folder that lives through the calls, a wall clock, a key."""

    def __init__(self, home, key=KEY):
        self.home, self.key, self.now, self.reader_envs = home, key, NOW, []

    @property
    def environ(self):
        return {"HERMES_HOME": str(self.home), **({"MONID_API_KEY": self.key} if self.key is not None else {})}

    def settings(self, **values):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / f"{gate.NAME}.json").write_text(json.dumps(values), encoding="utf-8")

    def stops(self):
        path = self.home / "cache" / gate.NAME / "state.json"
        return json.loads(path.read_text(encoding="utf-8"))["stops"] if path.exists() else {}

    def call(self, *argv, monid=None, archive=None, clock=None, sleep=None):
        """(the whole answer, even when it was saved to a file; the exit code)."""
        monid, archive = monid or Monid(), archive or Archive()
        clock = clock or Clock()

        def reader(child_argv, env, timeout):
            self.reader_envs.append(env)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = entry.main(child_argv, entry.Context(environ=env, transport=archive, monid=monid, clock=clock,
                                                            sleep=lambda s: None))
            return code, out.getvalue().encode()

        result, code = gate.run_action(list(argv), self.environ, reader=reader, clock=lambda: self.now,
                                       sleep=sleep or (lambda s: None))
        assert monid.answers == [], f"not asked for: {len(monid.answers)} answer(s)"
        assert monid.unexpected == [] and archive.unexpected == []
        file = result["meta"].get("output_file")
        return (json.loads(Path(file).read_text(encoding="utf-8")) if file else result), code
