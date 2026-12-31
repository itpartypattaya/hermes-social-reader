"""The gate: the only way the agent reaches the vendored readers.

1. Parses the agent's arguments against this plugin's own table of actions and flags, and rebuilds the
   argument list itself: an action or flag outside the table is refused before any reader starts, and
   every positional value goes after `--`, so a value such as `-ai` is never read as a flag.
2. Starts the reader (entry.py) with the current interpreter in isolated mode (`-I`), a short list of
   environment variables (no proxy variables), no standard input and a time limit. The one key this plugin knows, the
   user's optional MONID_API_KEY, goes only to the actions that can ask Monid.
3. Pauses a source after it refuses (rate limit, block, LinkedIn's login wall), per source, for a set time.
4. Cleans the text of every item (invisible, bidirectional and control characters, terminal escapes) and cuts
   very long fields; says per route what was tried (`meta.sources`) and marks partial answers.
5. Saves a large answer to files (text for the agent, JSON for programs) and prints a short envelope that points to
   them.
State: $HERMES_HOME/cache/hermes-social-reader/ (state.json, results/). Settings:
$HERMES_HOME/hermes-social-reader.json (optional). No other path is read or written.
"""

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from pathlib import Path

from socialreader import readable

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
    "telegram_service": True,    # the text of Telegram posts the web preview does not show, from tg.i-c-a.su
    "telegram_groups": True,     # public Telegram groups, through tg.i-c-a.su
    "monid": True,               # Monid, asked only when the user has set MONID_API_KEY
}
# Settings that keep the plugin from asking a source: one of a wrong type is an error, never the default.
ACCESS = ("channels_off", "telegram_service", "telegram_groups", "monid")
REDDIT_RETRY_SECONDS = 20
RETRY_LEFT = 10  # seconds a retry must still have to be worth starting
# `x read` and `x replies` go on for as many requests as asked: told how long they have, they stop by themselves and
# return what they read. The reserve covers one last slow request.
X_SECONDS, X_RESERVE = "SOCIAL_READER_SECONDS", 25
CHANNELS = ("hn", "x", "reddit", "appstore", "linkedin", "youtube", "bluesky", "telegram", "habr", "tiktok")
# The route a channel tries first: named in `meta.sources` when the channel is paused.
ROUTES = {"hn": "algolia", "x": "fxtwitter", "reddit": "arctic-shift", "appstore": "itunes",
          "linkedin": "linkedin-public", "youtube": "yt-dlp", "bluesky": "bluesky-appview",
          "telegram": "t.me-preview", "habr": "habr-pages", "tiktok": "monid"}
# Monid (monid.ai), on the user's own key: the only source of some actions, the second one of others. Paused on its own,
# for as long as the reader says; a run that cost money stops it until `doctor --reset`.
MONID, MONID_KEY = "monid", "MONID_API_KEY"
MONID_ONLY = {("reddit", "search"), ("tiktok", "search"), ("tiktok", "list"), ("tiktok", "read"),
              ("tiktok", "transcript"), ("youtube", "transcript")}
MONID_SECOND = {("reddit", "read"), ("reddit", "list")}
MONID_RESERVE = 10  # seconds of the limit left for the reader to print what it read
LONGEST_MONID_PAUSE = 25 * 3600
CHARGED = "charged"  # the code of the stop after a run that cost money
CHARGE_NEWS = ("a Monid request that should be free cost money. Tell the user at once: Monid is stopped, and does not start "
               "again by itself; they look at their Monid balance and run `read.py doctor --reset`")
NO_KEY = ("this needs the user's own free Monid key: they make one at monid.ai with the single right runs:create and put it "
          f"into Hermes' .env file as {MONID_KEY}=...; if it is there already, restart Hermes and open this skill again")
# Actions that read one requested thing: an empty answer there is a failure, not "nothing found". `telegram read`
# reads one thing only when it was given a post link (`input.post`); see `mark`.
EXPECTS_DATA = {("hn", "read"), ("x", "read"), ("x", "thread"), ("reddit", "read"), ("linkedin", "read"),
                ("bluesky", "read"), ("youtube", "comments"), ("telegram", "comments"), ("habr", "read"),
                ("tiktok", "read"), ("tiktok", "transcript"), ("youtube", "transcript")}
# Where every item after the first is a comment (cut shorter); in `x replies` every item is one.
COMMENTS_AFTER_FIRST = {("hn", "read"), ("reddit", "read"), ("linkedin", "read"), ("bluesky", "read"),
                        ("youtube", "comments"), ("telegram", "comments"), ("habr", "read"), ("tiktok", "read")}
# A pause that covers one action, not the whole source: YouTube asking a server's address to sign in stops comments,
# while search from the same address still works (19.12.2026).
ACTION_PAUSES = {("youtube", "comments", "blocked")}
# tg.i-c-a.su, Telegram's second route: paused on its own (a refusal there must not stop the web preview), for as long
# as the reader says (`pause_seconds` in its attempt), never longer than LONGEST_SERVICE_PAUSE.
SERVICE_ROUTE, SERVICE_PAUSE = "tg.i-c-a.su", "telegram service"
LONGEST_SERVICE_PAUSE = 30 * 86400 + 25 * 3600
POST_LIMIT, COMMENT_LIMIT = 8000, 6000
# The first item's name and limit where it is longer than a post.
FIRST_LIMITS = {("habr", "read"): ("article", 60000), ("tiktok", "transcript"): ("transcript", 100000),
                ("youtube", "transcript"): ("transcript", 100000)}
OK_OUTCOMES = ("ok", "no_results", "truncated")
LATEST_PAUSE = 4102444800  # 2100-01-01: a pause time past this, or not a finite number, is unreadable
SEPARATORS = {"\u2028": "\\u2028", "\u2029": "\\u2029", "\u0085": "\\u0085"}

# Terminal escapes (CSI, OSC, other ESC sequences), then single characters: C0 controls except tab and newline,
# DEL, C1 controls, soft hyphen, zero-width space and direction marks (with the Arabic letter mark and the Mongolian vowel
# separator), word joiners and invisible operators, deprecated format controls, bidi embeddings and isolates, BOM,
# interlinear annotation marks, Unicode tag characters (they spell hidden ASCII), supplementary variation selectors,
# lone surrogates. Variation selectors FE00-FE0F stay: emoji need them. So do the zero-width joiner and non-joiner,
# which are spelling in Persian and Indic scripts and hold composed emoji together, except where both neighbours are
# Latin, Greek or Cyrillic (below U+0590): there they do nothing and only hide.
_ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
_INVISIBLE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064"
                        "\u2066-\u206f\ufeff\ufff9-\ufffb\U000e0000-\U000e007f\U000e0100-\U000e01ef\ud800-\udfff]")
_JOINERS = re.compile("(?:(?<=[\x00-\u058f])|^)[\u200c\u200d]+(?=[\x00-\u058f]|$)")
RESULT_NAME = re.compile(r"[a-z]+-[a-z]+-\d{8}T\d{6}Z-[0-9a-f]{6}\.(?:json|txt)")  # what save_result names a file
NOT_CUT = {"id", "url"}  # links and IDs are cleaned but never cut: the agent quotes them as they are
MAX_PAUSE_HOURS = 720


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


def _language(value):
    if len(value) != 2 or not value.isascii() or not value.isalpha():
        raise argparse.ArgumentTypeError(f"two-letter language code expected, got {value!r}")
    return value.lower()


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
    ("reddit", "list"): ((("subreddit", None),), (("--limit", {"type": int}), ("--since", {"type": _date}))),
    ("reddit", "search"): ((("query", None),),
                           (("--sort", {"choices": ("relevance", "new", "top", "comments")}),
                            ("--period", {"choices": ("day", "week", "month", "year", "all")}), ("--limit", {"type": int}))),
    ("appstore", "search"): ((("query", None),), (("--country", {"type": _country}), ("--limit", {"type": int}))),
    ("appstore", "read"): ((("query", None),),
                           (("--country", {"type": _country}), ("--limit", {"type": int}),
                            ("--sort", {"choices": ("recent", "helpful")}), ("--max-requests", {"type": int}))),
    ("linkedin", "read"): ((("url", None),), ()),
    ("youtube", "search"): ((("query", None),), (("--limit", {"type": int}),)),
    ("youtube", "comments"): ((("video", None),), (("--limit", {"type": int}), ("--replies", {"type": int}),
                                                    ("--sort", {"choices": ("top", "new")}))),
    ("youtube", "transcript"): ((("video", None),), (("--lang", {"type": _language}),)),
    ("bluesky", "read"): ((("post", None),), (("--replies", {"type": int}),)),
    ("bluesky", "feed"): ((("author", None),), (("--limit", {"type": int}),)),
    ("telegram", "read"): ((("target", None),), (("--limit", {"type": int}), ("--before", {"type": int}))),
    # not "channel": that name is the source's own place in the parsed arguments
    ("telegram", "search"): ((("in_channel", None), ("words", None)), (("--limit", {"type": int}),)),
    ("telegram", "comments"): ((("target", None),), (("--limit", {"type": int}),)),
    ("habr", "read"): ((("target", None),), (("--limit", {"type": int}), ("--replies", {"type": int}),
                                             ("--sort", {"choices": ("top", "new")}))),
    ("habr", "list"): ((("target", None),), (("--limit", {"type": int}), ("--lang", {"choices": ("ru", "en")}))),
    ("tiktok", "search"): ((("query", None),),
                           (("--period", {"choices": ("day", "week", "month", "3months", "6months")}),
                            ("--sort", {"choices": ("relevance", "likes", "new")}), ("--limit", {"type": int}))),
    ("tiktok", "list"): ((("author", None),), (("--limit", {"type": int}),)),
    ("tiktok", "read"): ((("video", None),), (("--comments", {"type": int}),)),
    ("tiktok", "transcript"): ((("video", None),), ()),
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


def finite(value):
    """`value` with NaN and infinities (which strict JSON has no words for) replaced by None."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, list):
        return [finite(v) for v in value]
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    return value


def dump(result) -> str:
    """One line of strict JSON: line separators inside strings stay escaped, as the reader printed them."""
    line = json.dumps(finite(result), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # A lone surrogate (half an emoji from a source, an undecodable argv byte) cannot be UTF-8: print it escaped.
    line = line.encode("utf-8", "backslashreplace").decode("utf-8")
    for char, escaped in SEPARATORS.items():
        line = line.replace(char, escaped)
    return line


def _number(value) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:  # an integer too large for a float
        return False


def emit(result) -> None:
    line = dump(result).encode("utf-8", "backslashreplace")
    sys.stdout.flush()
    sys.stdout.buffer.write(line + b"\n")
    sys.stdout.buffer.flush()


# --- paths, settings and state ---------------------------------------------------------------

def hermes_home(environ) -> Path:
    """$HERMES_HOME, else Hermes' own platform default: Hermes on Windows keeps its home in
    %LOCALAPPDATA%\\hermes and does not export HERMES_HOME to terminal commands (checked on 1.0.6)."""
    home = (environ.get("HERMES_HOME") or "").strip()
    if home:
        return Path(home)
    if sys.platform == "win32":
        local = (environ.get("LOCALAPPDATA") or "").strip()
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "hermes"
    return Path.home() / ".hermes"


class SettingsError(Exception):
    pass


def _is_link(path) -> bool:
    """A symbolic link, or a Windows junction (which Path.is_symlink does not count)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == 0xA0000003  # ..._TAG_MOUNT_POINT


class Store:
    def __init__(self, environ, clock=time.time):
        root = hermes_home(environ)
        self.settings_file = root / f"{NAME}.json"
        self.dir = root / "cache" / NAME
        self.state_file = self.dir / "state.json"
        self.results = self.dir / "results"
        self.clock = clock

    # settings: no file means the defaults. A file that is there but unreadable may turn sources off, so it stops the call.
    def settings(self) -> tuple[dict, list[str]]:
        values, notes, name = dict(DEFAULTS), [], self.settings_file.name
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8-sig"))  # with or without a BOM
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except (OSError, ValueError) as e:
            if isinstance(e, FileNotFoundError) and not self.settings_file.is_symlink():
                return values, notes
            raise SettingsError(f"the settings file {name} cannot be read ({type(e).__name__}); it may turn sources off, "
                                "so nothing is read until the user repairs or deletes it") from None
        for key, default in DEFAULTS.items():
            if key not in data:
                continue
            value = data[key]
            if isinstance(default, bool):
                good = isinstance(value, bool)
            elif isinstance(default, list):
                good = isinstance(value, list) and all(isinstance(v, str) for v in value)
                unknown = [v for v in value if v not in CHANNELS] if good else []
                if unknown:
                    notes.append(f"settings: channels_off names unknown channel(s) {', '.join(unknown)}; "
                                 f"known: {', '.join(CHANNELS)}")
            else:
                good = _number(value) and value > 0 and (key != "pause_hours" or value <= MAX_PAUSE_HOURS)
            if good:
                values[key] = value
            elif key in ACCESS:
                raise SettingsError(f"the settings file {name} has a wrong value for {key} (expected "
                                    f"{'a list of channel names' if key == 'channels_off' else 'true or false'}); nothing "
                                    "is read until the user corrects it")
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
                    isinstance(v, dict) and _number(v.get("until")) and 0 < v["until"] < LATEST_PAUSE
                    for v in stops.values()):
                raise ValueError("bad stops")
            return data, False
        except (OSError, ValueError, KeyError, TypeError):
            return {"stops": {}}, True

    def save(self, state) -> None:
        """Write the whole state at once (temporary file, then rename), owner-only on POSIX."""
        if _is_link(self.dir):
            raise OSError(f"{self.dir} is a link, not the plugin's own folder")
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.state_file.with_name(f".state.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(state, indent=1))
            os.replace(tmp, self.state_file)
        finally:
            if tmp.exists():
                tmp.unlink()

    def update(self, channel, stop) -> bool:
        """Set (or, with None, lift) one channel's pause on the state as it is now, not as it was when the call
        began: a parallel call's pause and a reset made meanwhile survive. A pause in force is never made shorter or
        lifted here, so a call that ended later cannot undo the stop after a charge; only `doctor --reset` does. An
        unreadable file stays as it is."""
        state, broken = self.load()
        if broken:
            return False
        current = state["stops"].get(channel)
        if current and current["until"] > max(self.clock(), stop["until"] if stop else 0):
            return True
        if stop is None:
            if channel not in state["stops"]:
                return True
            del state["stops"][channel]
        else:
            state["stops"][channel] = stop
        self.save(state)
        return True

    def _linked(self) -> bool:
        """The cache or results folder is a link: never write or clean through it, it may lead anywhere."""
        return _is_link(self.dir) or _is_link(self.results)

    def save_result(self, result, channel: str, action: str) -> tuple[Path, Path]:
        """(the answer as JSON, the same answer as text whose lines the agent's file reader does not cut)."""
        if self._linked():
            raise OSError(f"{self.results} is a link, not the plugin's own folder")
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.results.mkdir(mode=0o700, exist_ok=True)
        stamp = dt.datetime.fromtimestamp(self.clock(), dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        name = f"{channel}-{action}-{stamp}-{secrets.token_hex(3)}"
        paths = self.results / f"{name}.json", self.results / f"{name}.txt"
        for path, text in zip(paths, (dump(result), readable.render(result, dump))):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        return paths

    def clean_results(self, keep_days) -> None:
        if self._linked() or not self.results.is_dir():
            return
        cutoff = self.clock() - keep_days * 86400
        for path in self.results.iterdir():
            if not RESULT_NAME.fullmatch(path.name):
                continue  # only the files save_result wrote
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


def pause_key(channel, action, code) -> str:
    """Where a pause is kept in the state: the channel, or "<channel> <action>" for a pause of one action."""
    return f"{channel} {action}" if (channel, action, code) in ACTION_PAUSES else channel


def pause_keys(channel, action) -> list:
    """The pauses that stop an action: its channel's, then its own if it can have one."""
    own = [f"{channel} {action}"] if any(c == channel and a == action for c, a, _ in ACTION_PAUSES) else []
    return [channel, *own]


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
        # cwd: the skill's own folder, so a program of the same name in the agent's working folder is never the
        # one started (Windows looks in the current folder first). -B: no bytecode written into the plugin.
        done = subprocess.run([sys.executable, "-I", "-B", str(ENTRY), *argv], env=env, stdin=subprocess.DEVNULL,
                              cwd=str(SCRIPTS.parent), capture_output=True, timeout=timeout, check=False)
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
            if words[1] == "tiktok":  # a video is read by its full link, its number is not enough
                hint = 'read.py tiktok read "<url>"'
        kept.append(hint)
    result["meta"]["help"] = kept


def tidy_texts(result) -> None:
    """Error texts from the vendored code name its command `rsrc`; here the command is read.py."""
    def fix(text):
        return text.replace("`rsrc ", "`read.py ") if isinstance(text, str) else text
    if isinstance(result.get("error"), dict):
        result["error"]["message"] = fix(result["error"].get("message"))
    for entry in result.get("meta", {}).get("failed") or []:
        if isinstance(entry, dict):
            entry["message"] = fix(entry.get("message"))


# --- text, routes, partial answers -----------------------------------------------------------

def clean(value, limit, cut):
    """`value` with every string cleaned and cut at `limit` (None: not cut); `cut` counts the cut strings."""
    if isinstance(value, str):
        text = _JOINERS.sub("", _INVISIBLE.sub("", _ESCAPES.sub("", value.replace("\r\n", "\n"))))
        if limit is not None and len(text) > limit:
            cut.append(len(text))
            text = f"{text[:limit]}\n[cut by hermes-social-reader: {limit} of {len(text)} characters]"
        return text
    if isinstance(value, list):
        return [clean(v, limit, cut) for v in value]
    if isinstance(value, dict):
        return {k: clean(v, None if k in NOT_CUT else limit, cut) for k, v in value.items()}
    return value


def clean_items(result, channel, action):
    cut, texts_cut = [], []
    items = result.get("items") or []
    name, first = FIRST_LIMITS.get((channel, action), ("posts", POST_LIMIT))
    for n, entry in enumerate(items):
        comment = (channel, action) == ("x", "replies") or ((channel, action) in COMMENTS_AFTER_FIRST and n > 0)
        limit = COMMENT_LIMIT if comment else first if n == 0 else POST_LIMIT
        clean(entry.get("text"), limit, texts_cut)
        items[n] = clean(entry, limit, cut)
    meta = result.setdefault("meta", {})
    for key in ("notes", "failed", "rejected"):
        if meta.get(key):
            meta[key] = clean(meta[key], POST_LIMIT, [])
    if isinstance(result.get("error"), dict):
        result["error"] = clean(result["error"], POST_LIMIT, [])
    if cut:
        result["meta"].setdefault("notes", []).append(
            f"{len(cut)} long field(s) cut ({name if name == 'posts' else 'the ' + name} at {first}, "
            f"comments at {COMMENT_LIMIT} characters)")
    if texts_cut:  # not only a copy in `raw`: the agent does not have the whole text
        meta["truncated"] = meta.get("truncated") or "text_cut"


def route_status(attempts) -> dict:
    """{route: {status, ms, error_code, tries}} in the order the routes were first tried."""
    sources = {}
    for a in attempts or []:
        if not isinstance(a, dict) or not isinstance(a.get("backend"), str):
            continue
        entry = sources.setdefault(a["backend"], {"status": "failed", "ms": 0, "error_code": None, "tries": 0})
        entry["tries"] += a["backend"] != MONID or a.get("requests") != 0  # no time left for a call: not a try
        if isinstance(a.get("ms"), int):
            entry["ms"] += a["ms"]
        if a.get("outcome") in OK_OUTCOMES:
            entry["status"], entry["error_code"] = "ok", None
        elif entry["status"] != "ok" or a["backend"] == MONID:  # several calls of one read: name the late failure too
            entry["error_code"] = a.get("outcome")
    return sources


def mark(result, channel, action):
    """Route status, `partial`, and no empty success for a read of one thing."""
    meta = result["meta"]
    meta["sources"] = route_status(meta.get("attempts"))
    items = result.get("items") or []
    one_post = (channel, action) == ("telegram", "read") and bool((result.get("input") or {}).get("post"))
    if result.get("ok") and not items and ((channel, action) in EXPECTS_DATA or one_post):
        result["ok"] = False
        result["error"] = {"code": "upstream_error",
                           "message": "the source answered without the requested item; try again later"}
    meta["partial"] = bool(meta.get("truncated") or items and (result.get("error") or meta.get("failed")
                                                               or meta.get("rejected")))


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
    try:
        settings, notes = store.settings()
    except SettingsError as e:
        return envelope(channel, action, code="config", message=str(e)), 2
    if channel in settings["channels_off"]:
        return envelope(channel, action, code="config", message=f"{channel} is turned off in {store.settings_file.name}",
                        notes=notes), 2
    state, broken = store.load()
    now = clock()
    if broken:
        notes.append(f"state file {store.state_file} is unreadable: every source stays paused until the user runs "
                     "`read.py doctor --reset`")
        return envelope(channel, action, code="config",
                        message="pause state unknown; ask the user to run `read.py doctor --reset`", notes=notes), 2
    asks_monid = (channel, action) in MONID_ONLY | MONID_SECOND
    key_value, why_not = _monid(store, environ, state, settings, now, notes) if asks_monid else (None, None)
    if (channel, action) in MONID_ONLY and why_not:
        refused = envelope(channel, action, code=why_not["code"], message=why_not["message"], notes=notes)
        if why_not["until"]:
            refused["meta"]["sources"] = {MONID: _skipped(why_not["code"])}
        return refused, 2 if why_not["code"] == "config" else 1
    archive_stop = None
    for key in [] if (channel, action) in MONID_ONLY else pause_keys(channel, action):
        stop = state["stops"].get(key)
        if stop and stop["until"] > now and key_value:  # only `reddit read` and `reddit list` have this second source
            archive_stop = stop
            continue
        if stop and stop["until"] > now:
            message = (f"{key} paused until {_iso(stop['until'])} after {stop.get('code')}; tell the user and "
                       "do not retry: the pause ends by itself")
            refused = envelope(channel, action, code=stop.get("code") or "rate_limited", message=message, notes=notes)
            refused["meta"]["sources"] = {ROUTES[channel]: _skipped(stop.get("code"))}
            if why_not and why_not["until"]:  # both sources of this action are paused
                both = "config" if why_not["code"] == "config" else "rate_limited"
                refused["error"] = {"code": both, "message": f"{message}. {why_not['message']}"}
                refused["meta"]["sources"][MONID] = _skipped(why_not["code"])
                return refused, 2 if both == "config" else 1
            return refused, 1
        if stop:
            _save_pause(store, key, None, notes)

    reader_argv = rebuild(args)
    if channel == "telegram" and action in ("read", "search"):
        reader_argv[2:2] = _service_flags(store, state, settings, action, now, notes)
    env, seconds = child_env(environ), settings["timeout_seconds"]
    if channel == "x":
        env[X_SECONDS] = str(max(seconds - X_RESERVE, seconds / 2))
    if key_value:
        env[MONID_KEY] = key_value
        env[X_SECONDS] = str(max(seconds - MONID_RESERVE, seconds / 2))
    if archive_stop:
        reader_argv[2:2] = ["--archive-paused", _iso(archive_stop["until"])]
    ends = time.monotonic() + seconds  # one limit for the whole call, the retry included
    code, out = reader(reader_argv, env, seconds)
    if key_value:  # a key the server put into a text it sent
        out = out.replace(key_value.encode(), b"[key removed]")
    result, code = read_envelope(code, out, channel, action)
    if reddit_timeout(result) and ends - time.monotonic() < REDDIT_RETRY_SECONDS + RETRY_LEFT:
        notes.append("Arctic Shift timed out; no time was left to retry")
    elif reddit_timeout(result):
        first, first_code = result, code
        sleep(REDDIT_RETRY_SECONDS)
        code, out = reader(reader_argv, env, ends - time.monotonic())
        result, code = read_envelope(code, out, channel, action)
        attempts = list(first.get("meta", {}).get("attempts") or []) + list(result.get("meta", {}).get("attempts") or [])
        notes.append("Arctic Shift timed out once; retried after 20 s")
        if not result.get("ok") and len(first.get("items") or []) > len(result.get("items") or []):
            if stop_reason(channel, action, (result.get("error") or {}).get("code")):
                first = {**first, "error": result["error"]}  # keep the data, but the refusal still pauses
            result, code = first, first_code  # the retry failed with less: keep what the first try read
            notes.append("The retry failed too; returned the first answer, which had more items")
        result.setdefault("meta", {})["attempts"] = attempts

    stop_code = (result.get("error") or {}).get("code")
    if channel == "x" and any(isinstance(a, dict) and a.get("backend") == "fxtwitter" and a.get("outcome") ==
                              "rate_limited" for a in (result.get("meta") or {}).get("attempts") or []):
        stop_code = "rate_limited"  # FxTwitter's limit pauses X even when vxtwitter saved this read
    if key_value:  # the final error may be Monid's: the archive is paused by what it said itself, and only by that
        stop_code = next((a.get("outcome") for a in (result.get("meta") or {}).get("attempts") or []
                          if isinstance(a, dict) and a.get("backend") == ROUTES["reddit"]
                          and a.get("outcome") in ("rate_limited", "blocked")), None)
        if _pause_monid(store, result, clock(), notes):  # never a success, whatever else was read
            result["ok"], result["error"], code = False, {"code": "config", "message": CHARGE_NEWS}, 2
    _pause_service(store, result, clock(), notes)
    if stop_reason(channel, action, stop_code) and result.get("backend") != SERVICE_ROUTE:
        until = clock() + settings["pause_hours"] * 3600
        key = pause_key(channel, action, stop_code)
        if _save_pause(store, key, {"until": until, "code": stop_code, "since": clock()}, notes):
            notes.append(f"{key} paused until {_iso(until)} after {stop_code}")
    tidy_help(result)
    tidy_texts(result)
    meta = result.setdefault("meta", {})
    meta["notes"] = [*meta.get("notes", []), *notes]
    clean_items(result, channel, action)
    was_ok = result.get("ok")
    mark(result, channel, action)
    if archive_stop:
        meta["sources"] = {ROUTES[channel]: _skipped(archive_stop.get("code")), **meta["sources"]}
    elif why_not and why_not["until"] and not (result["ok"] and result["items"]):
        meta["sources"][MONID] = _skipped(why_not["code"])
        meta["notes"].append(f"The second source was not asked: {why_not['message']}")
    if was_ok and not result["ok"]:
        code = 1

    store.clean_results(settings["keep_result_days"])
    limit = settings["inline_limit_bytes"]
    if len(dump(result).encode("utf-8")) <= limit:
        return result, code
    try:
        path, text_path = store.save_result(result, channel, action)
    except OSError as e:
        meta["notes"].append(f"answer not saved to a file ({type(e).__name__}): printed whole")
        return result, code
    short = {**result, "items": [],
             "meta": {**meta, "returned": 0, "text_file": str(text_path), "output_file": str(path),
                      "items_in_file": len(result.get("items", [])),
                      "notes": [*meta["notes"], "answer saved: read meta.text_file to its end with read_file; "
                                "meta.output_file is the same answer as JSON for programs"]}}
    if len(dump(short).encode("utf-8")) > limit:  # long failure lists stay in the file only
        for key in ("failed", "rejected"):
            short["meta"][f"{key}_in_file"] = len(short["meta"].get(key) or [])
            short["meta"][key] = []
    if len(dump(short).encode("utf-8")) > limit:  # a long batch: its input and attempts too
        short["input"], short["meta"]["input_in_file"] = {}, True
        short["meta"]["attempts_in_file"] = len(short["meta"].get("attempts") or [])
        short["meta"]["attempts"] = []
    return short, code


def _skipped(code) -> dict:
    return {"status": "skipped", "ms": None, "error_code": code, "tries": 0}


def monid_key(environ) -> str:
    return (environ.get(MONID_KEY) or "").strip()


def _monid(store, environ, state, settings, now, notes):
    """(the key, None) when Monid may be asked now, else (None, {code, message, until}); an ended pause is lifted."""
    def no(code, message, until=None):
        return None, {"code": code, "message": message, "until": until}
    if not settings["monid"]:
        return no("config", f"this is read only through Monid, which is turned off in {store.settings_file.name}")
    key = monid_key(environ)
    if not key:
        return no("config", NO_KEY)
    if not key.isascii() or not key.isprintable() or " " in key:
        bad = f"{MONID_KEY} holds characters that no key has: the user copies it into Hermes' .env again"
        notes.append(f"Monid was not asked: {bad}")
        return no("config", bad)
    stop = state["stops"].get(MONID)
    if stop and stop["until"] > now:
        if stop.get("code") == CHARGED:
            return no("config", CHARGE_NEWS, stop["until"])
        return no(stop.get("code") or "rate_limited", f"monid paused until {_iso(stop['until'])} after {stop.get('code')}; "
                  "tell the user and do not retry: the pause ends by itself", stop["until"])
    if stop:
        _save_pause(store, MONID, None, notes)
    return key, None


def _pause_monid(store, result, now, notes) -> bool:
    """Pause Monid when one of the reader's calls says so; True after a charge, which stops it until the user's reset."""
    calls = [a for a in (result.get("meta") or {}).get("attempts") or [] if isinstance(a, dict) and a.get("backend") == MONID]
    if any(a.get("charged") for a in calls):
        _save_pause(store, MONID, {"until": LATEST_PAUSE - 1, "code": CHARGED, "since": now}, notes)
        return True
    for call in calls:
        if _number(call.get("pause_seconds")) and call["pause_seconds"] > 0:
            until = now + min(call["pause_seconds"], LONGEST_MONID_PAUSE)
            if _save_pause(store, MONID, {"until": until, "code": call.get("outcome"), "since": now}, notes):
                notes.append(f"monid paused until {_iso(until)} after {call.get('outcome')}")
    return False


def _service_flags(store, state, settings, action, now, notes) -> list:
    """The reader's flags for tg.i-c-a.su: from the settings, and the pause when one is on (an ended one is lifted)."""
    flags = ["--service"] if settings["telegram_service"] else []
    if action == "read" and settings["telegram_groups"]:
        flags.append("--groups")
    stop = state["stops"].get(SERVICE_PAUSE)
    if stop and stop["until"] > now:
        return [*flags, "--service-paused", _iso(stop["until"])] if flags else []
    if stop:
        _save_pause(store, SERVICE_PAUSE, None, notes)
    return flags


def _pause_service(store, result, now, notes) -> None:
    """Pause tg.i-c-a.su when the reader's attempt there says for how long."""
    seconds = [a["pause_seconds"] for a in (result.get("meta") or {}).get("attempts") or []
               if isinstance(a, dict) and a.get("backend") == SERVICE_ROUTE and _number(a.get("pause_seconds"))
               and a["pause_seconds"] > 0]
    if not seconds:
        return
    until = now + min(max(seconds), LONGEST_SERVICE_PAUSE)
    code = next(a.get("outcome") for a in result["meta"]["attempts"] if a.get("pause_seconds") in seconds)
    if _save_pause(store, SERVICE_PAUSE, {"until": until, "code": code, "since": now}, notes):
        notes.append(f"{SERVICE_PAUSE} (tg.i-c-a.su) paused until {_iso(until)} after {code}")


def _save_pause(store, channel, stop, notes) -> bool:
    """Record (or lift) a pause; a state folder that cannot be written costs the pause, not the answer."""
    try:
        if store.update(channel, stop):
            return True
        notes.append("pause not saved: the state file is unreadable")
    except OSError as e:
        notes.append(f"pause for {channel} not saved ({type(e).__name__}): the state folder cannot be written")
    return False


def vendor_problems() -> list[str]:
    try:
        manifest = json.loads((VENDOR / "manifest.json").read_text(encoding="utf-8"))
        files = {path: entry["sha256"] for path, entry in manifest["files"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):  # not JSON, or not a manifest's shape
        return ["vendor/manifest.json unreadable"]
    problems = []
    for path, digest in sorted(files.items()):
        target = VENDOR / path
        if not target.is_file():
            problems.append(f"missing: {path}")
        elif hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            problems.append(f"changed: {path}")
    present = {p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob("*")
               if p.is_file() and "__pycache__" not in p.parts}
    known = set(files) | {"manifest.json", "VENDORED.md"}
    problems.extend(f"extra: {p}" for p in sorted(present - known))
    return problems


def doctor(argv, environ, *, clock=time.time, which=None):
    """Checks without network. `--reset` lifts every pause and rewrites an unreadable state file."""
    import shutil
    which = which or shutil.which
    store = Store(environ, clock)
    reset = argv == ["--reset"]
    if argv and not reset:
        return {"ok": False, "error": {"code": "usage", "message": "doctor takes only --reset"}}, 2
    linked = _is_link(store.dir)
    if reset and not linked:
        store.save({"stops": {}})
    try:
        settings, notes = store.settings()
    except SettingsError as e:
        settings, notes = str(e), []
    state, broken = store.load()
    now = clock()
    stops = {ch: {"until": _iso(s["until"]), "code": s.get("code")}
             for ch, s in state["stops"].items() if s["until"] > now}
    problems = vendor_problems()
    not_folder = store.dir.exists() and not store.dir.is_dir()
    report = {
        "ok": not problems and not broken and not not_folder and not linked and isinstance(settings, dict),
        "vendor": "ok" if not problems else problems,
        "yt_dlp": which("yt-dlp", path=environ.get("PATH")) or None,
        "monid_key": "set" if monid_key(environ) else "not set (optional)",
        "paused": stops,
        "state_file": (f"{store.dir} is a link: put a folder there, nothing is saved through a link" if linked
                       else f"{store.dir} is not a folder: move that file away" if not_folder
                       else "unreadable: run doctor --reset" if broken else "ok"),
        "settings": settings,
        "notes": notes + (["pauses lifted"] if reset and not linked else []),
        "python": sys.version.split()[0],
    }
    return report, 0 if report["ok"] else 1


def main(argv=None, environ=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    environ = os.environ if environ is None else environ
    try:
        if argv[:1] == ["doctor"]:
            report, code = doctor(argv[1:], environ)
        else:
            report, code = run_action(argv, environ)
    except OSError as e:  # the plugin's own folders: the agent still gets one envelope
        report, code = envelope(None, None, code="config",
                                message=f"local file error ({type(e).__name__}) in the plugin's state folder"), 2
    emit(report)
    return code
