"""`x read`, `x thread`, `x replies` through FxTwitter, without the cookie and browser backends.

The run functions are research-sources' (src/rsrc/channels/x/__init__.py at 9faa9c4,
Copyright (c) 2026 Samuel Zhang, MIT), with only the parts these three actions use.
"""

import argparse
import time

from rsrc import envelope as env
from rsrc.channels.x import fx
from rsrc.http import CapReached, Client, HttpError

CHANNEL = "x"
FX_BACKEND = "fxtwitter"
ENGAGEMENT = ("likes", "reposts", "replies", "quotes", "views")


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


def run_read(args, ctx) -> dict:
    input = {"posts": list(args.posts)}
    client = Client(min_interval=1, transport=ctx.transport, sleep=ctx.sleep)
    syndication = Client(min_interval=1, transport=ctx.transport, sleep=ctx.sleep)
    items, attempts, rejected, failed = [], [], [], []
    failures = []  # (code, message) in input order, for the all-failed error
    meta = {"attempts": attempts, "rejected": rejected, "failed": failed}
    for arg in args.posts:
        started, before = time.monotonic(), client.requests_made + syndication.requests_made
        try:
            record = fx.read(client, arg, syndication_client=syndication)
        except (HttpError, CapReached) as e:  # RateLimited (429) or the request cap: stop now
            code = error_code(e)
            attempts.append(env.attempt(FX_BACKEND, code, client.requests_made + syndication.requests_made - before,
                                        env.elapsed_ms(started)))
            if code == "truncated":
                meta["truncated"] = "request_cap"
                break
            return env.envelope(CHANNEL, "read", input, FX_BACKEND, items, meta=meta,
                                error=env.error(code, str(e)))
        requests = client.requests_made + syndication.requests_made - before
        if "error" in record:
            code = record["code"]
            attempts.append(env.attempt(FX_BACKEND, code, requests, env.elapsed_ms(started)))
            failed.append({"input": arg, "code": code, "message": record["error"]})
            failures.append((code, f"{arg}: {record['error']}"))
            continue
        attempts.append(env.attempt(record["source"], "ok", requests, env.elapsed_ms(started)))
        if str(record["id"]) != fx.parse_id(arg):
            rejected.append({"url": record["url"], "reason": "url_mismatch"})
            failures.append(("url_mismatch", f"{arg}: returned post {record['id']} is not the requested post"))
            continue
        items.append(to_item(record))
        cut = ["text"] if record["text_truncated"] else []
        if (record["quoted"] or {}).get("text_truncated"):
            cut.append("quoted post's text")
        if cut:
            meta.setdefault("notes", []).append(
                f"{record['id']}: X's embed endpoint sent only the start of the {' and the '.join(cut)} "
                "(a long post); FxTwitter was unavailable. Rerun later for the full text.")
    error = None
    if not items and failures and meta.get("truncated") is None:
        error = env.error(*failures[0])
    return env.envelope(CHANNEL, "read", input, FX_BACKEND, items, meta=meta, error=error)


def run_thread(args, ctx) -> dict:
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
    notes = ["1 post returned" if count == 1 else f"{count} posts returned"]
    if (total := fx.numbered_thread_total(records)) and total > count:
        notes.append(f"FxTwitter may have cut the thread short. The numbering indicates {total} posts.")
    elif count == 1:
        notes.append("FxTwitter shows no self-thread for this post")
    if parent:
        author = parent["author"]
        notes.append(f"Replies to @{author}: https://x.com/{author}/status/{parent['id']}")
    return env.envelope(CHANNEL, "thread", input, FX_BACKEND, map(to_item, records),
                        meta={"notes": notes, "attempts": [_attempt(FX_BACKEND, "ok", client, started)]})


def run_replies(args, ctx) -> dict:
    input = {"post": args.post, "rank": args.rank, "limit": args.limit}
    post_id = fx.parse_id(args.post)
    if not post_id:
        return env.envelope(CHANNEL, "replies", input, FX_BACKEND,
                            error=env.error("usage", f"not a post URL or ID: {args.post}"))
    client = Client(min_interval=1, transport=ctx.transport, sleep=ctx.sleep)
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
    except (HttpError, CapReached) as e:
        code = error_code(e)
        if code != "truncated":
            meta["attempts"] = [_attempt(FX_BACKEND, code, client, started)]
            return env.envelope(CHANNEL, "replies", input, FX_BACKEND, items, meta=meta,
                                error=env.error(code, str(e)))
        meta["truncated"] = "request_cap"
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
