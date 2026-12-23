"""`x read`, `x thread`, `x replies` through FxTwitter, without the cookie and browser backends.

The run functions are research-sources' (src/rsrc/channels/x/__init__.py at 9faa9c4,
Copyright (c) 2026 Samuel Zhang, MIT), with only the parts these three actions use. Added here: `x read`
falls back to vxtwitter (single posts only; it has no thread or replies route) when FxTwitter and X's
embed endpoint both fail for a post or FxTwitter rate-limits, never when the post does not exist. `x read` and
`x replies` stop by themselves when their time is up (SECONDS) and return what they read.
"""

import argparse
import datetime as dt
from dataclasses import replace
import json
import re
import time

from rsrc import envelope as env
from rsrc.channels.x import fx
from rsrc.channels.x.x_helpers import USER_AGENT
from rsrc.http import CapReached, Client, HttpError, single_hop_transport, urllib_transport

CHANNEL = "x"
FX_BACKEND = "fxtwitter"
ENGAGEMENT = ("likes", "reposts", "replies", "quotes", "views")
VX_BACKEND = "vxtwitter"
VX_API = "https://api.vxtwitter.com/i/status/{id}"
SECONDS = 125  # for one `x read` or `x replies`; the gate names another number in SECONDS_ENV
SECONDS_ENV = "SOCIAL_READER_SECONDS"
FALLBACK_CODES = ("network_error", "upstream_error", "rate_limited")
HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}")  # an X handle; anything else gets the /i/ link form


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {value}")
    return number


def register(subparsers) -> None:
    parser = subparsers.add_parser("x", help="X posts: read, thread, replies (FxTwitter, no login)")
    commands = parser.add_subparsers(dest="x_command", required=True, metavar="ACTION")
    p = commands.add_parser("read", help="read posts and articles")
    p.add_argument("posts", nargs="+", metavar="URL_OR_ID")
    p.set_defaults(run=run_read, action="read")
    p = commands.add_parser("thread", help="read an author's self-thread")
    p.add_argument("post", metavar="URL_OR_ID")
    p.set_defaults(run=run_thread, action="thread")
    p = commands.add_parser("replies", help="replies to a post")
    p.add_argument("post", metavar="URL_OR_ID")
    p.add_argument("--rank", choices=("likes", "recency"), default="likes")
    p.add_argument("--limit", type=positive_int, default=100)
    p.set_defaults(run=run_replies, action="replies")


class _Timed(Client):
    """A client that refuses to start a request after `ends`, through the request cap's own exception."""

    def __init__(self, ctx, ends):
        super().__init__(min_interval=1, transport=ctx.transport, sleep=ctx.sleep)
        self.ends = ends

    @property
    def spent(self) -> bool:
        return time.monotonic() >= self.ends

    def request_with_headers(self, *request):
        if self.spent:
            raise CapReached("the time for one call ran out")
        return super().request_with_headers(*request)


def _ends(ctx) -> float:
    return time.monotonic() + float(ctx.environ.get(SECONDS_ENV) or SECONDS)


def _single_hop(ctx):
    """X's hosts are the only ones asked: a redirect from a mirror is a failed answer, never followed."""
    return replace(ctx, transport=single_hop_transport) if ctx.transport is urllib_transport else ctx


def run_read(args, ctx) -> dict:
    ctx = _single_hop(ctx)
    input = {"posts": list(args.posts)}
    ends = _ends(ctx)
    client, syndication, vx_client = _Timed(ctx, ends), _Timed(ctx, ends), _Timed(ctx, ends)
    items, attempts, rejected, failed = [], [], [], []
    failures = []  # (code, message) in input order, for the all-failed error
    meta = {"attempts": attempts, "rejected": rejected, "failed": failed}
    fx_stop = None  # FxTwitter refused (429): the rest of this read goes to vxtwitter only
    for place, arg in enumerate(args.posts):
        started, before = time.monotonic(), client.requests_made + syndication.requests_made
        stop = None
        if fx_stop:
            stop, record = fx_stop, {"id": arg, "code": fx_stop["code"], "error": fx_stop["message"]}
        else:
            try:
                record = fx.read(client, arg, syndication_client=syndication)
            except (HttpError, CapReached) as e:  # RateLimited (429) or the request cap: stop now
                code = error_code(e)
                attempts.append(env.attempt(FX_BACKEND, code,
                                            client.requests_made + syndication.requests_made - before,
                                            env.elapsed_ms(started)))
                if code == "truncated":
                    meta["truncated"] = "time_cap"
                    meta.setdefault("notes", []).append(
                        f"The time for one call ran out: {len(args.posts) - place} of {len(args.posts)} posts were not "
                        f"read, from {arg} on. Ask for them in another call.")
                    if not items:
                        failures.append(("timeout", str(e)))
                    break
                stop = fx_stop = env.error(code, str(e))
                record = {"id": arg, "code": code, "error": str(e)}
            else:
                requests = client.requests_made + syndication.requests_made - before
                if "error" in record:
                    attempts.append(env.attempt(FX_BACKEND, record["code"], requests, env.elapsed_ms(started)))
                else:
                    attempts.append(env.attempt(record["source"], "ok", requests, env.elapsed_ms(started)))
        if "error" in record and record["code"] in FALLBACK_CODES and fx.parse_id(arg):
            fallback, reason = vx_read(vx_client, fx.parse_id(arg), attempts)
            if fallback:
                record, stop = fallback, None
            else:
                record = {**record, "error": f"{record['error']}; vxtwitter: {reason}"}
        if stop:
            return env.envelope(CHANNEL, "read", input, FX_BACKEND, items, meta=meta, error=stop)
        if "error" in record:
            code = record["code"]
            failed.append({"input": arg, "code": code, "message": record["error"]})
            failures.append((code, f"{arg}: {record['error']}"))
            continue
        if str(record["id"]) != fx.parse_id(arg):
            rejected.append({"url": record["url"], "reason": "url_mismatch"})
            failures.append(("url_mismatch", f"{arg}: returned post {record['id']} is not the requested post"))
            continue
        items.append(to_item(record))
        cut = ["text"] if record["text_truncated"] else []
        if (record["quoted"] or {}).get("text_truncated"):
            cut.append("quoted post's text")
        if cut or record.get("notes"):  # vxtwitter's notes name what it does not carry: an article's body, a poll
            meta["truncated"] = "post_text"
        if cut:
            meta.setdefault("notes", []).append(
                f"{record['id']}: X's embed endpoint sent only the start of the {' and the '.join(cut)} "
                "(a long post); FxTwitter was unavailable. Rerun later for the full text.")
        for note in record.get("notes", ()):
            meta.setdefault("notes", []).append(f"{record['id']}: {note}")
    error = None
    if not items and failures:
        error = env.error(*failures[0])
    return env.envelope(CHANNEL, "read", input, FX_BACKEND, items, meta=meta, error=error)


def run_thread(args, ctx) -> dict:
    ctx = _single_hop(ctx)
    input = {"post": args.post}
    post_id = fx.parse_id(args.post, status_only=True)
    if not post_id:
        return env.envelope(CHANNEL, "thread", input, FX_BACKEND,
                            error=env.error("usage", f"not a post URL or ID: {args.post}"))
    client = Client(min_interval=1, transport=ctx.transport, sleep=ctx.sleep)
    syndication = Client(min_interval=1, transport=ctx.transport, sleep=ctx.sleep)
    started = time.monotonic()
    try:
        records, parent = fx.thread(client, post_id, syndication_client=syndication)
    except HttpError as e:
        requests = client.requests_made + syndication.requests_made
        return env.envelope(CHANNEL, "thread", input, FX_BACKEND, error=env.error(e.code, str(e)),
                            meta={"attempts": [env.attempt(FX_BACKEND, e.code, requests, env.elapsed_ms(started))]})
    count = len(records)
    notes, truncated = ["1 post returned" if count == 1 else f"{count} posts returned"], None
    if (total := fx.numbered_thread_total(records)) and total > count:
        notes.append(f"FxTwitter may have cut the thread short. The numbering indicates {total} posts.")
        truncated = "thread_cut"
    elif count == 1:
        notes.append("FxTwitter shows no self-thread for this post")
    if parent:
        author = parent["author"]
        notes.append(f"Replies to @{author}: https://x.com/{author}/status/{parent['id']}")
    return env.envelope(CHANNEL, "thread", input, FX_BACKEND, map(to_item, records),
                        meta={"notes": notes, "attempts": [_attempt(FX_BACKEND, "ok", client, started)],
                              "truncated": truncated})


def run_replies(args, ctx) -> dict:
    ctx = _single_hop(ctx)
    input = {"post": args.post, "rank": args.rank, "limit": args.limit}
    post_id = fx.parse_id(args.post)
    if not post_id:
        return env.envelope(CHANNEL, "replies", input, FX_BACKEND,
                            error=env.error("usage", f"not a post URL or ID: {args.post}"))
    client = _Timed(ctx, _ends(ctx))
    items, meta = [], {}
    started = time.monotonic()
    replies = fx.replies(client, post_id, args.rank, args.limit)
    try:
        while True:
            items.append(to_item(next(replies)))
    except StopIteration as done:
        if shown := done.value:
            hint = " --rank likes may return more." if args.rank == "recency" else ""
            meta["notes"] = [f"FxTwitter stopped returning replies after {len(items)}; "
                             f"the post shows about {shown}.{hint}"]
            meta["truncated"] = "replies_cut"
    except (HttpError, CapReached) as e:
        code = error_code(e)
        if code == "truncated" and not items:
            code = "timeout"
        if code != "truncated":
            meta["attempts"] = [_attempt(FX_BACKEND, code, client, started)]
            return env.envelope(CHANNEL, "replies", input, FX_BACKEND, items, meta=meta,
                                error=env.error(code, str(e)))
        meta["truncated"] = "time_cap"
        meta["notes"] = [f"The time for one call ran out after {len(items)} of the {args.limit} replies asked for."]
    meta["attempts"] = [_attempt(FX_BACKEND, "ok" if items else "no_results", client, started)]
    return env.envelope(CHANNEL, "replies", input, FX_BACKEND, items, meta=meta)


def _votes(count: int) -> str:
    return f"{count:,} vote" if count == 1 else f"{count:,} votes"


def poll_text(poll: dict) -> str:
    details = []
    if status := (poll.get("time_left_en") or "").strip():
        details.append(status)
    if (total := poll.get("total_votes")) is not None:
        details.append(_votes(total))
    lines = ["Poll" + (": " + ", ".join(details) if details else "")]
    if not poll["choices"]:
        return lines[0] + "\nChoices unavailable."
    for choice in poll["choices"]:
        if not (choice.get("label") or "").strip():
            lines.append("- Choice unavailable.")
            continue
        percentage, count = choice.get("percentage"), choice.get("count")
        values = []
        if percentage is not None:
            values.append(f"{percentage}%")
        if count is not None:
            values.append(_votes(count))
        lines.append(f"- {choice['label']}: {', '.join(values) or 'result unavailable'}")
    return "\n".join(lines)


def to_item(record: dict) -> dict:
    counts = {k: record[k] for k in ENGAGEMENT if record.get(k) is not None}
    article = record["article"]
    text = article["text"] if article else record["text"]
    if record.get("poll") is not None:
        result = poll_text(record["poll"])
        text = f"{text}\n\n{result}" if isinstance(text, str) and text else result
    return env.item(id=record["id"], url=record["url"], title=article["title"] if article else None,
                    author=record["author"], published_at=record["created_at"], text=text, source=record["source"],
                    engagement=counts or None, raw=record)


def error_code(e: Exception) -> str:
    """Envelope error code the exception carries ("truncated" for the request cap, not an error)."""
    return "truncated" if isinstance(e, CapReached) else e.code


def _attempt(backend, outcome, client, started) -> dict:
    return env.attempt(backend, outcome, client.requests_made, env.elapsed_ms(started))


# --- vxtwitter fallback ----------------------------------------------------------------------

def vx_read(client, post_id, attempts):
    """(record, None) from vxtwitter for one post, or (None, reason). Appends one attempt."""
    started, before = time.monotonic(), client.requests_made
    try:
        status, body = client.request("GET", VX_API.format(id=post_id), {"User-Agent": USER_AGENT})
    except (HttpError, CapReached) as e:
        attempts.append(env.attempt(VX_BACKEND, error_code(e), client.requests_made - before, env.elapsed_ms(started)))
        return None, str(e)
    reason, code = None, "upstream_error"
    data = None
    if status == 429:
        reason, code = "HTTP 429", "rate_limited"
    elif status != 200:
        reason = f"HTTP {status}"
    else:
        try:
            data = json.loads(body)
        except ValueError:
            reason = "non-JSON response"
    if data is not None and not (isinstance(data, dict) and str(data.get("tweetID")) == post_id):
        data, reason, code = None, "did not return the requested post", "url_mismatch"
    if data is None:
        attempts.append(env.attempt(VX_BACKEND, code, client.requests_made - before, env.elapsed_ms(started)))
        return None, reason
    attempts.append(env.attempt(VX_BACKEND, "ok", client.requests_made - before, env.elapsed_ms(started)))
    return vx_record(data), None


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def vx_record(data: dict, *, nested=False) -> dict:
    """A record in the shape `to_item` and `run_read` use, from vxtwitter's flat answer."""
    screen_name = data.get("user_screen_name")
    handle = screen_name if isinstance(screen_name, str) and HANDLE.fullmatch(screen_name) else None
    post_id = str(data.get("tweetID"))
    epoch = data.get("date_epoch")
    try:
        created = (dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                   if isinstance(epoch, (int, float)) and not isinstance(epoch, bool) else None)
    except (OverflowError, OSError, ValueError):  # a date outside what a datetime holds, or NaN
        created = None
    extended = data.get("media_extended")
    media = [{"type": m.get("type"), "url": m.get("url")} for m in (extended if isinstance(extended, list) else [])
             if isinstance(m, dict) and isinstance(m.get("url"), str)]
    notes = []
    if data.get("article"):
        notes.append("an X article: vxtwitter does not carry article bodies")
    if data.get("pollData"):
        notes.append("a poll: vxtwitter does not carry poll results here")
    quoted = data.get("qrt")
    return {
        "id": post_id, "url": f"https://x.com/{handle or 'i'}/status/{post_id}", "author": handle,
        "name": data.get("user_name"), "created_at": created,
        "text": data.get("text") if isinstance(data.get("text"), str) else None, "source": VX_BACKEND,
        "likes": _count(data.get("likes")), "reposts": _count(data.get("retweets")),
        "replies": _count(data.get("replies")), "quotes": None, "views": None,
        "article": None, "poll": None, "text_truncated": False, "media": media,
        "reply_to_id": data.get("replyingToID"), "reply_to": data.get("replyingTo"),
        "quoted": vx_record(quoted, nested=True) if isinstance(quoted, dict) and not nested else None,
        "notes": notes,
    }
