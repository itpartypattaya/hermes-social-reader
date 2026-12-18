"""`reddit read`: one thread by its link, from the Arctic Shift archive. No live Reddit, no browser.

The link patterns and `parse_post` are research-sources' (src/rsrc/channels/reddit.py at 9faa9c4,
Copyright (c) 2026 Samuel Zhang, MIT). A share link (/s/) is refused here without a request: resolving
it needs live Reddit, which this plugin does not open.
"""

import re
import time
from urllib.parse import urlsplit

from rsrc import envelope as env
from rsrc import http
from rsrc.channels import reddit_archive

CHANNEL = "reddit"
MAX_COMMENTS = 200
SEARCH_LIMIT = 100  # the archive's largest page for comment search

_POST_URL = re.compile(r"^https?://(?:(?:www|old|new|np|m|sh)\.)?reddit\.com/(?:(?:r|u|user)/[^/]+/)?"
                       r"comments/([a-z0-9]+)(?:/[^/?#]+(?:/([a-z0-9]+))?)?(?:/?\.(?:json|rss))?/?(?:[?#].*)?$",
                       re.IGNORECASE | re.ASCII)
_SHORT_URL = re.compile(r"^https?://redd\.it/([a-z0-9]+)/?(?:[?#].*)?$", re.IGNORECASE | re.ASCII)
_SHARE_URL = re.compile(r"^https?://(?:(?:www|old|new|np|m|sh)\.)?reddit\.com(/(?:r|u|user)/[^/]+/s/[A-Za-z0-9]+)",
                        re.IGNORECASE)
_BARE_ID = re.compile(r"^(?:t3_)?([a-z0-9]{4,12})$", re.IGNORECASE | re.ASCII)

SHARE_REFUSAL = ("Reddit share links (/s/...) are not supported: opening one needs live Reddit. "
                 "Ask for the thread's permanent link (reddit.com/r/<sub>/comments/<id>/...) or its post ID.")


def register(subparsers, run=None) -> None:
    parser = subparsers.add_parser("reddit", help="Reddit threads by link, from the Arctic Shift archive")
    actions = parser.add_subparsers(dest="reddit_action", metavar="ACTION", required=True)
    read = actions.add_parser("read", help="one thread: the post and its top comments")
    read.add_argument("post", help="post or comment URL, redd.it link, t3_ID or ID")
    read.add_argument("--comments", type=int, default=50, help=f"comments, 0-{MAX_COMMENTS} (default 50)")
    read.set_defaults(run=run or run_read, action="read")


def parse_post(value: str) -> tuple[str, str | None] | None:
    value = value.strip()
    post = _POST_URL.match(value)
    if post:
        post_id, comment_id = post.groups()
        return post_id.lower(), comment_id.lower() if comment_id else None
    for pattern in (_SHORT_URL, _BARE_ID):
        match = pattern.match(value)
        if match:
            return match.group(1).lower(), None
    return None


def run_read(args, ctx) -> dict:
    input_ = {"post": args.post, "sort": "top", "comments": args.comments}
    if not 0 <= args.comments <= MAX_COMMENTS:
        return env.usage(CHANNEL, "read", f"--comments must be between 0 and {MAX_COMMENTS}, got {args.comments}")
    if _SHARE_URL.match(args.post.strip()):
        return env.usage(CHANNEL, "read", SHARE_REFUSAL)
    target = parse_post(args.post)
    if target is None:
        return env.usage(CHANNEL, "read", f"not a Reddit post URL or ID: {args.post.strip()!r}")
    post_id, comment_id = target
    if comment_id:
        input_["comment_id"] = comment_id
    result = reddit_archive.read(ctx, input_, post_id)
    if comment_id or not args.comments or not result["items"] or not _tree_timeout(result):
        return result
    return _flat_comments(ctx, input_, post_id, result)


def _tree_timeout(result) -> bool:
    message = (result.get("error") or {}).get("message") or ""
    return "HTTP 422 for comments/tree" in message and "Timeout" in message


def _flat_comments(ctx, input_, post_id, first):
    """A thread too large for the archive's comment tree: take its first comments by time from the flat
    comment search and rank them by score. On any failure keep `first` (the post and the tree timeout)."""
    started = time.monotonic()
    transport = http.single_hop_transport if ctx.transport is http.urllib_transport else ctx.transport
    client = http.Client(min_interval=0, max_requests=1, transport=transport, sleep=ctx.sleep)
    meta = first["meta"]
    post = first["items"][0]
    path = urlsplit(post["url"]).path
    try:
        rows = reddit_archive._rows(client, "comments/search", link_id=post_id, limit=SEARCH_LIMIT, sort="asc")
    except http.HttpError as exc:
        meta["attempts"].append(env.attempt(reddit_archive.BACKEND, exc.code, client.requests_made,
                                            env.elapsed_ms(started)))
        meta["notes"].append(f"The fallback to the archive's comment search failed too: {exc}")
        if exc.code in ("rate_limited", "blocked"):  # a refusal, not a slow tree: report it so the gate pauses
            first["error"] = env.error(exc.code, str(exc))
        return first
    depths, entries, skipped = {}, [], 0
    for row in rows:
        id_ = row.get("id") if isinstance(row, dict) else None
        parent = row.get("parent_id") if isinstance(row, dict) else None
        if (not isinstance(id_, str) or not reddit_archive.ID.fullmatch(id_) or id_ in depths
                or row.get("link_id") != post["id"] or not isinstance(parent, str)):
            skipped += 1
            continue
        if parent == post["id"]:
            depth = 0
        else:  # rows come oldest first, so a fetched parent is already in `depths`; -1 means unknown
            parent_depth = depths.get(parent[3:], -1) if parent.startswith("t1_") else -1
            depth = parent_depth + 1 if parent_depth >= 0 else -1
        try:
            entries.append(reddit_archive._item(row, post["id"], path, {}, depth=depth))
        except http.HttpError:
            skipped += 1
            continue
        depths[id_] = depth
    if not entries and (post["engagement"]["comments"] or 0) > 0:
        meta["attempts"].append(env.attempt(reddit_archive.BACKEND, "upstream_error", client.requests_made,
                                            env.elapsed_ms(started)))
        meta["notes"].append("The archive's comment search returned no usable comment for a post with comments.")
        return first
    selected = sorted(entries, key=reddit_archive._score_order)[:input_["comments"]]
    notes = [*meta["notes"],
             f"The archive timed out building this thread's comment tree (HTTP 422), so the comments come from "
             f"its comment search instead: the first {len(rows)} comments by time, ranked by archived score. "
             "Top comments posted later are missing, and a reply whose parent was not fetched has a null depth.",
             f"Returned {len(selected)} of {len(entries)} comments from the search."]
    removed = sum(marker == "[removed]" for _, marker in selected)
    deleted = sum(marker == "[deleted]" for _, marker in selected)
    if removed or deleted:
        notes.append(f"Arctic Shift marked {deleted} returned comments as deleted and {removed} as removed. "
                     "Their contents are shown as placeholders.")
    if skipped:
        notes.append(f"Skipped {skipped} search records that were malformed, duplicated or from another post.")
    attempts = [*meta["attempts"], env.attempt(reddit_archive.BACKEND, "ok", client.requests_made,
                                               env.elapsed_ms(started))]
    items = [post, *(item for item, _ in selected)]
    return env.envelope(CHANNEL, "read", input_, reddit_archive.BACKEND, items,
                        meta={"attempts": attempts, "notes": notes, "truncated": "comment_search"})
