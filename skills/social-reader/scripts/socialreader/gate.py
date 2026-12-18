"""The gate: the only way the agent reaches the vendored readers.

1. Parses the agent's arguments against this plugin's own table of actions and flags, and rebuilds the
   argument list itself: an action or flag outside the table is refused before any reader starts, and
   every positional value goes after `--`, so a value such as `-ai` is never read as a flag.
2. Starts the reader (entry.py) with the current interpreter in isolated mode (`-I`), a short list of
   environment variables (no proxy variables, no keys), no standard input and a time limit.
3. Pauses a source after it refuses (rate limit, block, LinkedIn's login wall), per source, for a set time.
4. Saves a large answer to a file and prints a short envelope that points to it.
State: $HERMES_HOME/cache/hermes-social-reader/ (state.json, results/). Settings:
$HERMES_HOME/hermes-social-reader.json (optional). No other path is read or written.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

NAME = "hermes-social-reader"
SCRIPTS = Path(__file__).resolve().parent.parent
ENTRY = SCRIPTS / "socialreader" / "entry.py"
VENDOR = SCRIPTS.parent / "vendor"

PASSED_ENV = ("PATH", "HOME", "LANG", "TMPDIR",
              # Windows: Python's socket layer needs SYSTEMROOT; the rest locate the profile, temp and programs.
              "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")

DEFAULTS = {
    "pause_hours": 6,            # how long a source stays paused after it refused
    "inline_limit_bytes": 20000,  # a larger envelope goes to a file
    "keep_result_days": 7,       # saved answers older than this are deleted
    "timeout_seconds": 150,      # one reader run, all requests included
    "channels_off": [],          # channels this installation does not use
}
REDDIT_RETRY_SECONDS = 20
CHANNELS = ("hn", "x", "reddit", "appstore", "linkedin", "youtube")


# --- the table of actions ----------------------------------------------------------------------

def _date(value):
    dt.date.fromisoformat(value)
    return value


def _positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {value}")
    return number


def _country(value):
    if len(value) != 2 or not value.isascii() or not value.isalpha():
        raise argparse.ArgumentTypeError(f"two-letter country code expected, got {value!r}")
    return value.lower()


ITEM_KEYS = ("id", "url", "title", "author", "published_at", "text", "source", "engagement", "raw")


def _fields(value):
    names = [name.strip() for name in value.split(",") if name.strip()]
    unknown = [name for name in names if name not in ITEM_KEYS]
    if unknown or not names:
        raise argparse.ArgumentTypeError(f"choose fields from {', '.join(ITEM_KEYS)}")
    return names


# (channel, action) -> (positionals as (name, nargs), options as (flag, kwargs))
ACTIONS = {
    ("hn", "search"): ((("query", None),),
                       (("--since", {"type": _date}), ("--until", {"type": _date}),
                        ("--sort", {"choices": ("relevance", "date")}), ("--limit", {"type": int}))),
    ("hn", "read"): ((("item", None),), (("--comments", {"type": int}),)),
    ("x", "read"): ((("posts", "+"),), ()),
    ("x", "thread"): ((("post", None),), ()),
    ("x", "replies"): ((("post", None),),
                       (("--rank", {"choices": ("likes", "recency")}), ("--limit", {"type": _positive}))),
    ("reddit", "read"): ((("post", None),), (("--comments", {"type": int}),)),
    ("appstore", "search"): ((("query", None),), (("--country", {"type": _country}), ("--limit", {"type": int}))),
    ("appstore", "read"): ((("query", None),),
                           (("--country", {"type": _country}), ("--limit", {"type": int}),
                            ("--sort", {"choices": ("recent", "helpful")}), ("--max-requests", {"type": int}))),
    ("linkedin", "read"): ((("url", None),), ()),
    ("youtube", "search"): ((("query", None),), (("--limit", {"type": int}),)),
}


class UsageError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def __init__(self, **kwargs):
        super().__init__(allow_abbrev=False, add_help=False, **kwargs)

    def error(self, message):
        raise UsageError(message)


def build_parser() -> Parser:
    parser = Parser(prog="read.py")
    channels = parser.add_subparsers(dest="channel", required=True, parser_class=Parser)
    by_channel = {}
    for (channel, action), (positionals, options) in ACTIONS.items():
        if channel not in by_channel:
            by_channel[channel] = channels.add_parser(channel).add_subparsers(dest="action", required=True,
                                                                               parser_class=Parser)
        sub = by_channel[channel].add_parser(action)
        for name, nargs in positionals:
            sub.add_argument(name, nargs=nargs)
        for flag, kwargs in options:
            sub.add_argument(flag, **kwargs)
        group = sub.add_mutually_exclusive_group()
        group.add_argument("--fields", type=_fields)
        group.add_argument("--brief", action="store_true")
    return parser


def rebuild(args) -> list[str]:
    """The reader's argument list: options first, then `--` and the positional values."""
    positionals, options = ACTIONS[(args.channel, args.action)]
    argv = [args.channel, args.action]
    for flag, _ in options:
        value = getattr(args, flag[2:].replace("-", "_"))
        if value is not None:
            argv += [flag, str(value)]
    if args.fields:
        fields = list(args.fields) if "url" in args.fields else [*args.fields, "url"]
        argv += ["--fields", ",".join(fields)]
    elif args.brief:
        argv.append("--brief")
    argv.append("--")
    for name, nargs in positionals:
        value = getattr(args, name)
        argv += list(value) if nargs == "+" else [value]
    return argv


# --- envelopes -------------------------------------------------------------------------------

def envelope(channel, action, *, code=None, message=None, notes=()):
    return {"ok": code is None, "channel": channel, "action": action, "input": None, "backend": None, "items": [],
            "meta": {"attempts": [], "sources": {}, "rejected": [], "failed": [], "truncated": None,
                     "notes": list(notes), "returned": 0},
            "error": {"code": code, "message": message} if code else None}


def exit_code(result) -> int:
    err = result.get("error")
    if err:
        return 2 if err.get("code") in ("usage", "config") else 1
    return 0 if result.get("items") or result.get("meta", {}).get("items_in_file") else 66


def dump(result) -> str:
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def emit(result) -> None:
    line = dump(result).encode("utf-8", "backslashreplace")
    sys.stdout.flush()
    sys.stdout.buffer.write(line + b"\n")
    sys.stdout.buffer.flush()


# --- paths, settings and state ---------------------------------------------------------------

def hermes_home(environ) -> Path:
    home = environ.get("HERMES_HOME")
    return Path(home) if home else Path.home() / ".hermes"


class Store:
    def __init__(self, environ, clock=time.time):
        root = hermes_home(environ)
        self.settings_file = root / f"{NAME}.json"
        self.dir = root / "cache" / NAME
        self.state_file = self.dir / "state.json"
        self.results = self.dir / "results"
        self.clock = clock

    # settings: every field falls back to its default on its own
    def settings(self) -> tuple[dict, list[str]]:
        values, notes = dict(DEFAULTS), []
        if not self.settings_file.exists():
            return values, notes
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except (OSError, ValueError) as e:
            return values, [f"settings file {self.settings_file.name} unreadable ({type(e).__name__}); defaults used"]
        for key, default in DEFAULTS.items():
            if key not in data:
                continue
            value = data[key]
            if isinstance(default, list):
                good = isinstance(value, list) and all(isinstance(v, str) for v in value)
            else:
                good = isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
            if good:
                values[key] = value
            else:
                notes.append(f"settings: {key} ignored (bad value); default {default!r} used")
        return values, notes

    # state: pauses per channel; unreadable means unknown, and unknown means paused
    def load(self):
        """(state, broken): state is {"stops": {...}}; broken is True when the file exists but cannot be read."""
        if not self.state_file.exists():
            return {"stops": {}}, False
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            stops = data["stops"]
            if not isinstance(stops, dict) or not all(
                    isinstance(v, dict) and isinstance(v.get("until"), (int, float)) for v in stops.values()):
                raise ValueError("bad stops")
            return data, False
        except (OSError, ValueError, KeyError, TypeError):
            return {"stops": {}}, True

    def save(self, state) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_name(f".state.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def save_result(self, text: str, channel: str, action: str) -> Path:
        self.results.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.fromtimestamp(self.clock(), dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.results / f"{channel}-{action}-{stamp}-{secrets.token_hex(3)}.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def clean_results(self, keep_days) -> None:
        if not self.results.is_dir():
            return
        cutoff = self.clock() - keep_days * 86400
        for path in self.results.glob("*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass  # removed by a parallel run, or not ours to remove: the next run tries again


# --- stops -----------------------------------------------------------------------------------

def stop_reason(channel, action, code):
    """Whether an error pauses the channel. One route per channel in this plugin, so the channel is the area."""
    if code == "rate_limited":
        return True
    if code == "blocked":
        return (channel, action) != ("x", "read")  # one post refused: the next post may be readable
    if code == "auth_failed":
        return channel == "linkedin"  # LinkedIn's login wall covers every public page for a while
    return False


def _iso(epoch) -> str:
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def reddit_timeout(result) -> bool:
    err = result.get("error") or {}
    message = (err.get("message") or "").lower()
    return result.get("channel") == "reddit" and err.get("code") == "upstream_error" \
        and "http 422" in message and "timeout" in message


# --- the reader ------------------------------------------------------------------------------

def child_env(environ) -> dict:
    return {key: environ[key] for key in PASSED_ENV if key in environ}


def run_reader(argv, env, timeout):
    """(exit code, stdout bytes) of one reader run; (None, b"") when the time ran out."""
    try:
        done = subprocess.run([sys.executable, "-I", str(ENTRY), *argv], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return None, b""
    return done.returncode, done.stdout


def read_envelope(code, out, channel, action):
    if code is None:
        return envelope(channel, action, code="timeout", message="the reader ran out of time and was stopped"), 1
    try:
        result = json.loads(out.decode("utf-8").strip().splitlines()[-1])
        if not isinstance(result, dict) or "items" not in result or "meta" not in result:
            raise ValueError
    except (ValueError, IndexError, UnicodeError):
        return envelope(channel, action, code="upstream_error",
                        message=f"the reader exited ({code}) without an envelope"), 1
    return result, code


def tidy_help(result) -> None:
    """Hints name this script, and only actions it has."""
    hints = result.get("meta", {}).get("help")
    if not hints:
        return
    kept = []
    for hint in hints:
        if hint.startswith("rsrc "):
            words = hint.split()
            if len(words) < 3 or (words[1], words[2]) not in ACTIONS:
                continue
            hint = "read.py " + hint[len("rsrc "):]
        kept.append(hint)
    result["meta"]["help"] = kept


# --- main ------------------------------------------------------------------------------------

def run_action(argv, environ, *, reader=run_reader, sleep=time.sleep, clock=time.time):
    """(envelope, exit code) for one action. Prints nothing."""
    try:
        args = build_parser().parse_args(argv)
    except UsageError as e:
        words = [w for w in argv[:2] if not w.startswith("-")]
        channel = words[0] if words else None
        action = words[1] if len(words) > 1 else None
        hint = "this plugin's actions: " + ", ".join(f"{c} {a}" for c, a in ACTIONS)
        return envelope(channel, action, code="usage", message=f"{e}; {hint}"), 2
    channel, action = args.channel, args.action
    store = Store(environ, clock)
    settings, notes = store.settings()
    if channel in settings["channels_off"]:
        return envelope(channel, action, code="config", message=f"{channel} is turned off in {store.settings_file.name}",
                        notes=notes), 2
    state, broken = store.load()
    now = clock()
    if broken:
        notes.append(f"state file {store.state_file} is unreadable: every source stays paused until "
                     "`read.py doctor --reset`")
        return envelope(channel, action, code="config", message="pause state unknown; run `read.py doctor --reset`",
                        notes=notes), 2
    stop = state["stops"].get(channel)
    if stop and stop["until"] > now:
        message = (f"{channel} paused until {_iso(stop['until'])} after {stop.get('code')}; "
                   "`read.py doctor --reset` lifts it")
        return envelope(channel, action, code=stop.get("code") or "rate_limited", message=message, notes=notes), 1
    if stop:
        del state["stops"][channel]
        store.save(state)

    reader_argv = rebuild(args)
    env = child_env(environ)
    code, out = reader(reader_argv, env, settings["timeout_seconds"])
    result, code = read_envelope(code, out, channel, action)
    if reddit_timeout(result):
        sleep(REDDIT_RETRY_SECONDS)
        code, out = reader(reader_argv, env, settings["timeout_seconds"])
        result, code = read_envelope(code, out, channel, action)
        notes.append("Arctic Shift timed out once; retried after 20 s")

    err = result.get("error") or {}
    if stop_reason(channel, action, err.get("code")):
        until = clock() + settings["pause_hours"] * 3600
        state["stops"][channel] = {"until": until, "code": err["code"], "since": clock()}
        store.save(state)
        notes.append(f"{channel} paused until {_iso(until)} after {err['code']}")
    tidy_help(result)
    meta = result.setdefault("meta", {})
    meta["notes"] = [*meta.get("notes", []), *notes]

    store.clean_results(settings["keep_result_days"])
    text = dump(result)
    if len(text.encode("utf-8")) > settings["inline_limit_bytes"]:
        path = store.save_result(text, channel, action)
        short = {**result, "items": [],
                 "meta": {**meta, "output_file": str(path), "items_in_file": len(result.get("items", [])),
                          "notes": [*meta["notes"], f"answer saved to {path}: read that file"]}}
        return short, code
    return result, code


def vendor_problems() -> list[str]:
    try:
        manifest = json.loads((VENDOR / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["vendor/manifest.json unreadable"]
    problems = []
    for path, entry in sorted(manifest.get("files", {}).items()):
        target = VENDOR / path
        if not target.is_file():
            problems.append(f"missing: {path}")
        elif hashlib.sha256(target.read_bytes()).hexdigest() != entry.get("sha256"):
            problems.append(f"changed: {path}")
    present = {p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob("*.py") if "__pycache__" not in p.parts}
    problems.extend(f"extra: {p}" for p in sorted(present - set(manifest.get("files", {}))))
    return problems


def doctor(argv, environ, *, clock=time.time, which=None):
    """Checks without network. `--reset` lifts every pause and rewrites an unreadable state file."""
    import shutil
    which = which or shutil.which
    store = Store(environ, clock)
    reset = argv == ["--reset"]
    if argv and not reset:
        return {"ok": False, "error": {"code": "usage", "message": "doctor takes only --reset"}}, 2
    if reset:
        store.save({"stops": {}})
    settings, notes = store.settings()
    state, broken = store.load()
    now = clock()
    stops = {ch: {"until": _iso(s["until"]), "code": s.get("code")}
             for ch, s in state["stops"].items() if s["until"] > now}
    problems = vendor_problems()
    report = {
        "ok": not problems and not broken,
        "vendor": "ok" if not problems else problems,
        "yt_dlp": which("yt-dlp", path=environ.get("PATH")) or None,
        "paused": stops,
        "state_file": "unreadable: run doctor --reset" if broken else "ok",
        "settings": settings,
        "notes": notes + (["pauses lifted"] if reset else []),
        "python": sys.version.split()[0],
    }
    return report, 0 if report["ok"] else 1


def main(argv=None, environ=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    environ = os.environ if environ is None else environ
    if argv[:1] == ["doctor"]:
        report, code = doctor(argv[1:], environ)
    else:
        report, code = run_action(argv, environ)
    emit(report)
    return code
