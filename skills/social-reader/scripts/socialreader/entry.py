"""The reader process: parses an argument list the gate built, runs one vendored action, prints one envelope.

Started by the gate (read.py) as `python -I entry.py ...` with a short environment list. Only the actions
of this plugin are registered; the vendored modules hold more (a YouTube transcript, a LinkedIn profile)
that no argument list can reach. `main` and `Context` keep research-sources' cli.py contract
(src/rsrc/cli.py at 9faa9c4, Copyright (c) 2026 Samuel Zhang, MIT), so its channel tests run against them.
"""

import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent.parent
_VENDOR = _SCRIPTS.parent / "vendor"
for _path in (str(_VENDOR), str(_SCRIPTS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import argparse  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
from dataclasses import dataclass, field, replace  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from typing import Callable, Mapping  # noqa: E402

from rsrc import envelope as env  # noqa: E402
from rsrc import http, proc, views  # noqa: E402
from rsrc.channels import appstore, hn, linkedin, youtube  # noqa: E402
from rsrc.channels.x.x_helpers import USER_AGENT  # noqa: E402

from socialreader import (bluesky_read, habr_read, monid, reddit_read, telegram_read, tiktok_read,  # noqa: E402
                          x_read, youtube_comments, youtube_transcript)


@dataclass
class Context:
    """Everything a channel may touch outside the process; injected in tests."""
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    transport: Callable = http.urllib_transport
    redirect: Callable = http.redirect_transport
    runner: Callable = proc.run
    sleep: Callable = time.sleep
    monid: Callable = monid.transport
    clock: Callable = time.monotonic


class UsageError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def __init__(self, **kwargs):
        super().__init__(allow_abbrev=False, **kwargs)

    def error(self, message):
        raise UsageError(message)


def own_agent_transport(method, url, headers, body):
    """One hop, as LinkedIn, Arctic Shift, Bluesky and Telegram reads use, with this plugin's User-Agent in place of
    the vendored code's (which names the upstream project)."""
    headers = {k: v for k, v in (headers or {}).items() if k.lower() != "user-agent"}
    headers["User-Agent"] = USER_AGENT
    return http.single_hop_response(method, url, headers, body)


def _own_agent(ctx):
    return replace(ctx, transport=own_agent_transport) if ctx.transport is http.urllib_transport else ctx


def _linkedin_read(args, ctx):
    return linkedin.run(args, _own_agent(ctx))


def _reddit_archive(ctx):
    ctx = _own_agent(ctx)
    return replace(ctx, transport=reddit_read.name_outages(ctx.transport))


def _reddit_read(args, ctx):
    return reddit_read.run_read(args, _reddit_archive(ctx))


def _bluesky_read(args, ctx):
    return bluesky_read.run_read(args, _own_agent(ctx))


def _bluesky_feed(args, ctx):
    return bluesky_read.run_feed(args, _own_agent(ctx))


def _register_bluesky(subparsers):
    bluesky_read.register(subparsers, read=_bluesky_read, feed=_bluesky_feed)


def _reddit_list(args, ctx):
    return reddit_read.run_list(args, _reddit_archive(ctx))


def _telegram_read(args, ctx):
    return telegram_read.run_read(args, _own_agent(ctx))


def _telegram_search(args, ctx):
    return telegram_read.run_search(args, _own_agent(ctx))


def _telegram_comments(args, ctx):
    return telegram_read.run_comments(args, _own_agent(ctx))


def _register_telegram(subparsers):
    telegram_read.register(subparsers, read=_telegram_read, search=_telegram_search, comments=_telegram_comments)


def _habr_read(args, ctx):
    return habr_read.run_read(args, _own_agent(ctx))


def _habr_list(args, ctx):
    return habr_read.run_list(args, _own_agent(ctx))


def _register_habr(subparsers):
    habr_read.register(subparsers, read=_habr_read, list_run=_habr_list)


def _hn_read(args, ctx):
    """The vendored parser takes only an https link: a link written without the scheme gets it; the host is checked there."""
    if re.match(r"news\.ycombinator\.com/", args.item.strip(), re.IGNORECASE):
        args.item = "https://" + args.item.strip()
    return hn.run_read(args, ctx)


def _register_hn(subparsers):
    hn.register(subparsers)
    _children(subparsers.choices["hn"])["read"].set_defaults(run=_hn_read)


def _register_reddit(subparsers):
    reddit_read.register(subparsers, run=_reddit_read, list_run=_reddit_list)


def _register_linkedin(subparsers):
    parser = subparsers.add_parser("linkedin", help="read a public LinkedIn post")
    read = parser.add_subparsers(dest="action", required=True).add_parser("read")
    read.add_argument("url")
    read.set_defaults(run=_linkedin_read)


def _register_youtube(subparsers):
    parser = subparsers.add_parser("youtube", help="YouTube video search and comments via yt-dlp (no key)")
    actions = parser.add_subparsers(dest="youtube_action", metavar="ACTION", required=True)
    search = actions.add_parser("search")
    search.add_argument("query", metavar="QUERY")
    search.add_argument("--limit", type=int, default=10, help=f"videos, 1-{youtube.MAX_LIMIT} (default 10)")
    search.set_defaults(run=youtube_comments.run_search, action="search")
    youtube_comments.register(actions)
    youtube_transcript.register(actions)


# Channels as research-sources' cli.py lists them: anything with `register(subparsers)`.
CHANNELS: list = [x_read, SimpleNamespace(register=_register_reddit), SimpleNamespace(register=_register_hn),
                  SimpleNamespace(register=_register_linkedin), SimpleNamespace(register=_register_youtube), appstore,
                  SimpleNamespace(register=_register_bluesky), SimpleNamespace(register=_register_telegram),
                  SimpleNamespace(register=_register_habr), tiktok_read]


def build_parser() -> Parser:
    parser = Parser(prog="social-reader", description="Read-only public sources. Prints one JSON envelope.")
    channels = parser.add_subparsers(dest="channel", metavar="CHANNEL", required=True)
    for module in CHANNELS:
        module.register(channels)
    for channel in channels.choices.values():
        for sub in _children(channel).values():
            views.add_options(sub)
    return parser


def _children(parser) -> dict:
    return next((a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction)), {})


def print_envelope(envelope: dict) -> None:
    if warning := envelope.get("warning"):
        try:
            os.write(2, (warning + "\n").encode("utf-8", "backslashreplace"))
        except OSError:
            pass  # The JSON still carries the warning if the stderr reader closed its pipe.
    line = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    for char in (" ", " ", "\u0085"):
        line = line.replace(char, f"\\u{ord(char):04x}")
    line = line.encode("utf-8", "backslashreplace").decode("utf-8")
    if sys.stdout.encoding and sys.stdout.encoding.lower().replace("-", "") != "utf8" and hasattr(sys.stdout, "buffer"):
        sys.stdout.flush()
        sys.stdout.buffer.write(line.encode("utf-8") + b"\n")
        sys.stdout.buffer.flush()
        return
    print(line, flush=True)


def _word(argv, index):
    words = list(argv[:2])
    if index >= len(words) or any(w.startswith("-") for w in words[:index + 1]):
        return None
    return words[index]


def main(argv=None, ctx: Context | None = None) -> int:
    ctx = ctx or Context()
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except UsageError as e:
        result = env.usage(_word(argv, 0), _word(argv, 1), str(e))
    except SystemExit as e:  # --help
        return e.code
    else:
        try:
            result = args.run(args, ctx)
            views.render(result, args)
        except Exception as e:  # noqa: BLE001  type only: str(e) could carry request details
            result = env.envelope(args.channel, args.action, None, None,
                                  error=env.error("upstream_error", f"internal error: {type(e).__name__}"))
    result["meta"]["returned"] = len(result["items"])
    print_envelope(result)
    return env.exit_code(result)


if __name__ == "__main__":
    sys.exit(main())
