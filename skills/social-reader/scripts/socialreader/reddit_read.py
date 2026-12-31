"""`reddit read`: one thread by its link; `reddit list`: a subreddit's latest posts; `reddit search`: posts by words.

`read` and `list` ask the Arctic Shift archive first, without a key. When it fails or has nothing and the user has a
Monid key, Monid is asked for what is missing; what the archive did give is kept. `search` is Monid only: the archive
has no search over all of Reddit. No live Reddit and no browser from here.

The link patterns and `parse_post` are research-sources' (src/rsrc/channels/reddit.py at 9faa9c4,
Copyright (c) 2026 Samuel Zhang, MIT). A share link (/s/) is refused here without a request: resolving
it needs live Reddit, which this plugin does not open.
"""

import argparse
import calendar
import datetime as dt
import re
import time
from urllib.parse import urlsplit

from rsrc import envelope as env
from rsrc import http
from rsrc.channels import reddit_archive

from socialreader import monid, reddit_monid

CHANNEL = "reddit"
MAX_COMMENTS = 200
SEARCH_LIMIT = 100  # the archive's largest page for comment search
LIST_PAGE = 100  # the archive's largest page: most fresh posts in it are removed, so ask for all of it
MAX_LIST, DEFAULT_LIST = 100, 25
MAX_QUERY = 300
# The archive's failures that Monid may make good. Not `usage` and `url_mismatch`: there the link itself is wrong.
SECOND_SOURCE = ("not_found", "upstream_error", "network_error", "timeout", "rate_limited", "blocked")

_POST_URL = re.compile(r"^(?:https?://)?(?:(?:www|old|new|np|m|sh)\.)?reddit\.com/(?:(?:r|u|user)/[^/]+/)?"
                       r"comments/([a-z0-9]+)(?:/[^/?#]+(?:/([a-z0-9]+))?)?(?:/?\.(?:json|rss))?/?(?:[?#].*)?$",
                       re.IGNORECASE | re.ASCII)
_SHORT_URL = re.compile(r"^(?:https?://)?redd\.it/([a-z0-9]+)/?(?:[?#].*)?$", re.IGNORECASE | re.ASCII)
_SHARE_URL = re.compile(r"^(?:https?://)?(?:(?:www|old|new|np|m|sh)\.)?reddit\.com(/(?:r|u|user)/[^/]+/s/[A-Za-z0-9]+)",
                        re.IGNORECASE)
_BARE_ID = re.compile(r"^(?:t3_)?([a-z0-9]{4,12})$", re.IGNORECASE | re.ASCII)
_SUBREDDIT_URL = re.compile(r"^(?:https?://)?(?:(?:www|old|new|np|m|sh)\.)?reddit\.com/r/([^/?#]+)(?:[/?#].*)?$",
                            re.IGNORECASE)
_SUBREDDIT_NAME = re.compile(r"^/?r/([^/]+)/?$", re.IGNORECASE)

SHARE_REFUSAL = ("Reddit share links (/s/...) are not supported: opening one needs live Reddit. "
                 "Ask for the thread's permanent link (reddit.com/r/<sub>/comments/<id>/...) or its post ID.")


def register(subparsers, run=None, list_run=None) -> None:
    parser = subparsers.add_parser("reddit", help="Reddit threads and posts, from the Arctic Shift archive or Monid")
    actions = parser.add_subparsers(dest="reddit_action", metavar="ACTION", required=True)
    read = actions.add_parser("read", help="one thread: the post and its top comments")
    read.add_argument("post", help="post or comment URL, redd.it link, t3_ID or ID")
    read.add_argument("--comments", type=int, default=50, help=f"comments, 0-{MAX_COMMENTS} (default 50)")
    read.set_defaults(run=run or run_read, action="read")
    listing = actions.add_parser("list", help="a subreddit's latest posts")
    listing.add_argument("subreddit", help="python, r/python or a reddit.com/r/... link")
    listing.add_argument("--limit", type=int, default=DEFAULT_LIST, help=f"posts, 1-{MAX_LIST} (default {DEFAULT_LIST})")
    listing.add_argument("--since", help="only posts from this date on (YYYY-MM-DD, UTC)")
    listing.set_defaults(run=list_run or run_list, action="list")
    for sub in (read, listing):  # from the gate: the archive refused, do not ask it before this time
        sub.add_argument("--archive-paused", help=argparse.SUPPRESS)
    search = actions.add_parser("search", help="posts by words, on the user's own Monid key")
    search.add_argument("query")
    search.add_argument("--sort", choices=reddit_monid.SORTS, default="relevance")
    search.add_argument("--period", choices=tuple(reddit_monid.PERIODS), default="month")
    search.add_argument("--limit", type=int, default=reddit_monid.PAGE,
                        help=f"posts, 1-{reddit_monid.PAGE} (default {reddit_monid.PAGE})")
    search.set_defaults(run=run_search, action="search", backend=None)  # `backend`: the vendored hints look at it


def parse_subreddit(value: str) -> str | None:
    """The subreddit's name from `python`, `r/python`, `/r/python` or a reddit.com link into it; None otherwise."""
    value = value.strip()
    match = _SUBREDDIT_URL.match(value) or _SUBREDDIT_NAME.match(value)
    name = match.group(1) if match else value
    if len(name) > 21 or not reddit_archive.SUBREDDIT.fullmatch(name):
        return None
    return name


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


def name_outages(transport):
    """`transport`, with an outage of the archive reported as one. The archive's API has no redirects, but when it is
    broken it can redirect to itself (30.12.2026); the vendored reader takes that HTML page for a refusal, which
    would pause Reddit. A Cloudflare challenge is a refusal and is left to the reader, whatever its status."""
    def request(method, url, headers, body):
        response = transport(method, url, headers, body)
        status, answer_headers = response[0], response[1] if len(response) == 3 else {}
        if 300 <= status < 400 or (status >= 500 and not answer_headers.get("cf-mitigated")):
            raise http.HttpError(f"the Reddit archive this plugin reads (Arctic Shift) is not working now (HTTP {status}). "
                                 "The fault is on its side, not in the link or the settings; try again later")
        return response
    return request


def run_search(args, ctx) -> dict:
    query = args.query.strip()
    if not 1 <= len(query) <= MAX_QUERY:
        return env.usage(CHANNEL, "search", f"the search text must have 1-{MAX_QUERY} characters, got {len(query)}")
    if not 1 <= args.limit <= reddit_monid.PAGE:
        return env.usage(CHANNEL, "search", f"--limit must be between 1 and {reddit_monid.PAGE}, got {args.limit}")
    return reddit_monid.search(monid.Session(ctx), query, args.sort, args.period, args.limit)


def _paused(action, input_, until):
    """The archive's part of an answer when the gate says not to ask it."""
    return env.envelope(CHANNEL, action, input_, reddit_archive.BACKEND,
                        error=env.error("rate_limited", f"it was not asked: paused until {until} after it refused"))


def _second_source(ctx, archive, ask) -> dict:
    """The archive's answer when it is good or Monid may not be asked; else Monid's, with what the archive gave and why
    it was not enough. `ask` gets the archive's post when only its comments are missing."""
    error, items = archive["error"], archive["items"]
    if not monid.available(ctx) or (error["code"] not in SECOND_SOURCE if error else items):
        return archive
    answer = ask(items[0] if items else None)
    meta, notes = answer["meta"], archive["meta"]["notes"] if items else []
    meta["attempts"] = [*archive["meta"]["attempts"], *meta["attempts"]]
    if not error and answer["error"] and answer["error"]["code"] != "config":
        # The archive's "nothing here" stands: Monid only could not add to it. A bad key or a charge is not hidden so.
        archive["meta"]["attempts"] = meta["attempts"]
        archive["meta"]["failed"].append({"input": "monid", **answer["error"]})
        archive["meta"]["notes"].append(f"Monid, the second source, could not be read: {answer['error']['message']}")
        return archive
    why = f"failed: {error['message']}" if error else "has no posts here."
    meta["notes"] = [*notes, f"The Reddit archive (Arctic Shift), the first source, {why}",
                     *(["The post is the archive's copy; its comments were asked of Monid."] if items else []), *meta["notes"]]
    if items and len(answer["items"]) == 1 and meta["failed"] and not answer["error"]:
        failure = meta["failed"][0]  # both sources failed to give the comments
        answer["ok"], answer["error"] = False, env.error(failure["code"], f"the comments: {failure['message']}")
    return answer


def run_read(args, ctx) -> dict:
    session = monid.Session(ctx)  # before the archive: its time counts too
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
    result = (_paused("read", input_, args.archive_paused) if args.archive_paused
              else reddit_archive.read(ctx, input_, post_id))
    if not comment_id and args.comments and result["items"] and _tree_timeout(result):
        result = _flat_comments(ctx, input_, post_id, result)
    return _second_source(ctx, result, lambda post: reddit_monid.thread(session, input_, post_id, post))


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


def run_list(args, ctx) -> dict:
    session = monid.Session(ctx)
    input_ = {"subreddit": args.subreddit, "limit": args.limit, "since": args.since}
    if not 1 <= args.limit <= MAX_LIST:
        return env.usage(CHANNEL, "list", f"--limit must be between 1 and {MAX_LIST}, got {args.limit}")
    params = {}
    if args.since is not None:
        try:
            params["after"] = calendar.timegm(dt.date.fromisoformat(args.since).timetuple())
        except ValueError:
            return env.usage(CHANNEL, "list", f"--since must be a date as YYYY-MM-DD, got {args.since!r}")
    name = parse_subreddit(args.subreddit)
    if name is None:
        return env.usage(CHANNEL, "list", f"not a subreddit: {args.subreddit.strip()!r}; give its name, "
                         "r/<name> or a reddit.com/r/<name> link")
    input_["subreddit"] = name
    archive = _paused("list", input_, args.archive_paused) if args.archive_paused else _archive_list(ctx, input_, params)
    return _second_source(ctx, archive, lambda _: reddit_monid.latest(session, input_))


def _archive_list(ctx, input_, params) -> dict:
    name, limit, since = input_["subreddit"], input_["limit"], input_["since"]
    started = time.monotonic()
    client = http.Client(min_interval=0, max_requests=1, transport=ctx.transport, sleep=ctx.sleep)
    notes = ["This is an Arctic Shift archive copy of Reddit."]
    try:
        rows = reddit_archive._rows(client, "posts/search", subreddit=name, limit=LIST_PAGE, sort="desc", **params)
    except http.HttpError as exc:
        message = str(exc)
        if "HTTP 422" in message and "Timeout" in message:
            message += "; the archive is busy: try again in a few minutes"
        return env.envelope(CHANNEL, "list", input_, reddit_archive.BACKEND, error=env.error(exc.code, message),
                            meta={"attempts": [env.attempt(reddit_archive.BACKEND, exc.code, client.requests_made,
                                                           env.elapsed_ms(started))], "notes": notes})
    items, removed, skipped, newest = [], 0, 0, None
    for row in rows:
        id_ = row.get("id") if isinstance(row, dict) else None
        sub = row.get("subreddit") if isinstance(row, dict) else None
        if (not isinstance(id_, str) or not reddit_archive.ID.fullmatch(id_)
                or not isinstance(sub, str) or sub.lower() != name.lower()):
            skipped += 1
            continue
        try:
            item, placeholder = reddit_archive._item(row, "t3_" + id_, f"/r/{sub}/comments/{id_}/", {})
        except http.HttpError:
            skipped += 1
            continue
        if item["published_at"] and (newest is None or item["published_at"] > newest):
            newest = item["published_at"]
        if placeholder:
            removed += 1
        elif len(items) < limit:
            items.append(item)
    if newest:
        notes.append(f"The newest post the archive has here is from {newest}; the archive can lag Reddit by about a "
                     "day. Posts are newest first; scores and comment counts are archive snapshots.")
    if removed:
        notes.append(f"Left out {removed} posts of the archive's page of {len(rows)} that it marks as removed or "
                     "deleted (Reddit no longer shows them).")
    if skipped:
        notes.append(f"Skipped {skipped} records that were malformed, unreadable or from another subreddit.")
    if not rows:
        notes.append("The archive has no posts for this subreddit in this period. The subreddit may be private, may "
                     "not exist, or may not be archived; the archive's answer does not say which.")
        if since is not None:
            notes.append("The archive lags Reddit by about a day, so the newest posts may not be in it yet.")
    elif len(items) < limit and (removed or skipped):
        notes.append(f"Returned {len(items)} of {limit} posts asked for: the rest of the archive's page of "
                     f"{len(rows)} was removed or unreadable.")
    elif len(items) < limit:
        notes.append(f"Returned {len(items)} of {limit} posts asked for: the archive has only {len(rows)} posts "
                     "here for this period.")
    truncated = "entries_unreadable" if skipped else None
    if len(rows) >= LIST_PAGE and (since is not None or len(items) < limit):
        truncated = "archive_page"  # the archive has older posts than the one page read
    if len(rows) >= LIST_PAGE and since is not None:
        notes.append(f"Only the archive's {LIST_PAGE} newest posts were read: older posts of the period from "
                     f"--since {since} on were not.")
    return env.envelope(CHANNEL, "list", input_, reddit_archive.BACKEND, items,
                        meta={"attempts": [env.attempt(reddit_archive.BACKEND, "ok", client.requests_made,
                                                       env.elapsed_ms(started))], "notes": notes,
                              "truncated": truncated})
