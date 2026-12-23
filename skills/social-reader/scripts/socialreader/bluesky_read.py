"""`bluesky read` and `bluesky feed`: public posts from Bluesky's public AppView (public.api.bsky.app), without
signing in. One request for `read`, up to three for `feed` (pages by cursor), never a redirect (the gate's reader
sends them with this plugin's agent).

Posts whose author set the `!no-unauthenticated` label ("do not show me to people who are not signed in") are
not shown: this plugin reads as someone who is not signed in, so it keeps to the label as the app does.
Search is not offered: Bluesky does not document it on the public host, and that host refuses it.
"""

import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from rsrc import envelope as env
from rsrc import http

CHANNEL = "bluesky"
BACKEND = "bluesky-appview"
API = "https://public.api.bsky.app/xrpc/"
WEB = "https://bsky.app"
POSTS = "app.bsky.feed.post"
MAX_REPLIES = MAX_LIMIT = 100
DEFAULT_REPLIES = DEFAULT_LIMIT = 20
# Bluesky assembles an author's threads per page: a page of 3 came back with 2 posts, a page of 5 left out a thread
# that pages of 12-100 show (19.12.2026). So the feed asks for at least FEED_PAGE posts and follows the cursor.
FEED_PAGE = 30
FEED_REQUESTS = 3
THREAD_DEPTH = 3
QUOTE_CHARS = 300
HIDE_LABEL = "!no-unauthenticated"
SOURCE_NOTE = "Read from Bluesky's public AppView without signing in."
HIDDEN = ("the author asked not to show their posts to people who are not signed in (the !no-unauthenticated "
          "label); this plugin reads without signing in, so it does not show them")

_HANDLE = re.compile(r"(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?",
                     re.ASCII)
_DID = re.compile(r"did:(?:plc:[a-z2-7]{24}|web:[a-z0-9.-]+(?:%3a[0-9]+)?)", re.ASCII)
_RKEY = re.compile(r"[A-Za-z0-9._~:-]{1,512}", re.ASCII)
_POST_URL = re.compile(r"^(?:https?://)?bsky\.app/profile/([^/?#]+)/post/([^/?#]+)/?(?:[?#].*)?$", re.IGNORECASE)
_AT_URI = re.compile(r"^at://([^/?#]+)/app\.bsky\.feed\.post/([^/?#]+)$")
_PROFILE_URL = re.compile(r"^(?:https?://)?bsky\.app/profile/([^/?#]+)/?(?:[?#].*)?$", re.IGNORECASE)


def register(subparsers, read=None, feed=None) -> None:
    parser = subparsers.add_parser("bluesky", help="Bluesky posts from the public AppView, without signing in")
    actions = parser.add_subparsers(dest="bluesky_action", metavar="ACTION", required=True)
    p = actions.add_parser("read", help="one post and its replies")
    p.add_argument("post", help="bsky.app post link or at:// address")
    p.add_argument("--replies", type=int, default=DEFAULT_REPLIES,
                   help=f"replies, 0-{MAX_REPLIES} (default {DEFAULT_REPLIES})")
    p.set_defaults(run=read or run_read, action="read")
    p = actions.add_parser("feed", help="an author's latest posts")
    p.add_argument("author", help="handle, @handle, DID or bsky.app profile link")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"posts, 1-{MAX_LIMIT} (default {DEFAULT_LIMIT})")
    p.set_defaults(run=feed or run_feed, action="feed")


# --- input ------------------------------------------------------------------------------------------------

def _actor(value: str) -> str | None:
    value = value.lower()
    return value if _DID.fullmatch(value) or _HANDLE.fullmatch(value) else None


def parse_actor(value: str) -> str | None:
    """A handle or DID from `handle`, `@handle`, a DID or a bsky.app profile link; None for anything else."""
    value = value.strip()
    profile = _PROFILE_URL.match(value)
    if profile:
        value = profile.group(1)
    elif value.startswith("@"):
        value = value[1:]
    return _actor(value)


def parse_post(value: str) -> tuple[str, str] | None:
    """(handle or DID, record key) from a bsky.app post link or an at:// post address; None for anything else."""
    match = _POST_URL.match(value.strip()) or _AT_URI.match(value.strip())
    if not match:
        return None
    actor, rkey = _actor(match.group(1)), match.group(2)
    if not actor or not _RKEY.fullmatch(rkey) or rkey in (".", ".."):
        return None
    return actor, rkey


# --- the request ------------------------------------------------------------------------------------------

def _xrpc_error(body) -> tuple[str, str] | None:
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        return None
    if isinstance(data, dict) and isinstance(data.get("error"), str):
        message = data.get("message")
        return data["error"][:80], (message.strip()[:200] if isinstance(message, str) else "")
    return None


def _reset(headers) -> str:
    value = headers.get("RateLimit-Reset") if hasattr(headers, "get") else None
    if isinstance(value, str) and value.isdecimal():
        try:
            stamp = datetime.fromtimestamp(int(value), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OverflowError, OSError, ValueError):
            stamp = None
        if stamp:
            return f" (the limit resets at {stamp})"
    value = headers.get("Retry-After") if hasattr(headers, "get") else None
    return f" (retry after {value} s)" if isinstance(value, str) and value.isdecimal() else ""


def _get(client, method, params) -> dict:
    url = API + method + "?" + urlencode(params)
    status, headers, body = client.request_with_headers("GET", url, {"Accept": "application/json"})
    if status == 429:
        raise http.RateLimited(f"Bluesky rate limit (HTTP 429){_reset(headers)}; stopped without retrying")
    if status in (400, 404) and (xrpc := _xrpc_error(body)):  # a 403 is always a refusal (below)
        name, message = xrpc
        if name == "InvalidRequest" and message.startswith("Invalid app.bsky."):  # our request, not the post
            raise http.HttpError(f"Bluesky refused this plugin's request (HTTP {status} {name}): {message}")
        raise http.NotFound(f"Bluesky: {name}" + (f": {message}" if message else ""))
    if status != 200:
        if status < 500 and not 300 <= status < 400:  # a redirect page is a failed answer, not a block
            http.raise_refusal(status, body, "Bluesky")
        raise http.HttpError(f"Bluesky returned HTTP {status} for {method}")
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):  # a very deep answer can exceed the decoder's depth
        raise http.HttpError(f"Bluesky returned invalid JSON for {method}") from None
    if not isinstance(data, dict):
        raise http.HttpError(f"Bluesky returned an unexpected answer for {method}")
    return data


# --- posts ------------------------------------------------------------------------------------------------

def _labels(view) -> list[str]:
    values = []
    for holder in (view, view.get("author") if isinstance(view, dict) else None):
        labels = holder.get("labels") if isinstance(holder, dict) else None
        for label in labels if isinstance(labels, list) else []:
            if isinstance(label, dict) and isinstance(label.get("val"), str):
                values.append(label["val"])
    return values


def _hidden(view) -> bool:
    return HIDE_LABEL in _labels(view)


def _is_post(view) -> bool:
    return (isinstance(view, dict) and isinstance(view.get("uri"), str) and view["uri"].startswith("at://")
            and isinstance(view.get("author"), dict) and isinstance(view["author"].get("did"), str))


def _name(author) -> str | None:
    handle = author.get("handle") if isinstance(author, dict) else None
    if isinstance(handle, str) and handle and handle != "handle.invalid":
        return handle
    did = author.get("did") if isinstance(author, dict) else None
    return did if isinstance(did, str) else None


def web_url(uri, author=None) -> str | None:
    """The bsky.app link of an at:// post address, with the author's handle when known."""
    if not isinstance(uri, str):
        return None
    parts = uri.removeprefix("at://").split("/")
    if not uri.startswith("at://") or len(parts) != 3 or parts[1] != POSTS:
        return None
    return f"{WEB}/profile/{_name(author) or parts[0]}/post/{parts[2]}"


def _link(shown: str, uri: str) -> str:
    """The text a link facet covers, as its full address: the app shows a long link shortened ("site/pa...")."""
    bare = uri.split("://", 1)[-1]
    stripped = shown.strip()
    if stripped in (uri, uri.rstrip("/"), bare, bare.rstrip("/")):
        return uri
    prefix = stripped.rstrip(".…")
    if stripped.endswith(("...", "…")) and prefix and (uri.startswith(prefix) or bare.startswith(prefix)):
        return uri
    return f"{shown} ({uri})"


def _text(record) -> str:
    text = record.get("text") if isinstance(record, dict) else None
    if not isinstance(text, str):
        return ""
    data = text.encode("utf-8", "replace")  # a lone surrogate (valid in JSON) becomes "?"
    links = []
    facets = record.get("facets")
    for facet in facets if isinstance(facets, list) else []:
        index = facet.get("index") if isinstance(facet, dict) else None
        features = facet.get("features") if isinstance(facet, dict) else None
        if not isinstance(index, dict) or not isinstance(features, list):
            continue
        start, end = index.get("byteStart"), index.get("byteEnd")
        uri = next((f.get("uri") for f in features if isinstance(f, dict)
                    and str(f.get("$type", "")).endswith("#link") and isinstance(f.get("uri"), str)
                    and f["uri"].startswith(("https://", "http://"))), None)
        if uri and type(start) is int and type(end) is int and 0 <= start < end <= len(data):
            links.append((start, end, uri))
    parts, position = [], 0
    for start, end, uri in sorted(links):
        if start < position:
            continue  # overlapping facets: keep the first
        try:
            data[:start].decode("utf-8")
            shown = data[start:end].decode("utf-8")
        except UnicodeDecodeError:
            continue  # offsets inside a character: leave the text as written
        parts += [data[position:start], _link(shown, uri).encode("utf-8")]
        position = end
    parts.append(data[position:])
    return b"".join(parts).decode("utf-8", "replace").strip()


def _media(embed) -> list[str]:
    kind = str(embed.get("$type", ""))
    lines = []
    if kind.endswith("images#view"):
        images = embed.get("images")
        for image in images if isinstance(images, list) else []:
            alt = image.get("alt") if isinstance(image, dict) else None
            lines.append(f"[image: {alt.strip()}]" if isinstance(alt, str) and alt.strip() else "[image]")
    elif kind.endswith("video#view"):
        alt = embed.get("alt")
        lines.append(f"[video: {alt.strip()}]" if isinstance(alt, str) and alt.strip() else "[video]")
    elif kind.endswith("external#view"):
        card = embed.get("external") if isinstance(embed.get("external"), dict) else {}
        uri, title = card.get("uri"), card.get("title")
        if isinstance(uri, str) and uri.startswith(("https://", "http://")):
            lines.append(f"[link card] {title.strip()}: {uri}" if isinstance(title, str) and title.strip()
                         else f"[link card] {uri}")
    return lines


def _quote(record) -> tuple[list[str], dict | None]:
    kind = str(record.get("$type", "")) if isinstance(record, dict) else ""
    if kind.endswith("#viewNotFound"):
        return ["[quoted post not found]"], None
    if kind.endswith("#viewBlocked"):
        return ["[quoted post unavailable: blocked]"], None
    if kind.endswith("#viewDetached"):
        return ["[quoted post detached by its author]"], None
    if not kind.endswith("#viewRecord") or not _is_post(record):
        return ["[embedded record]"], None
    if _hidden(record):
        return ["[quoted post hidden: its author asked not to be shown to people who are not signed in]"], None
    author = _name(record["author"])
    text = _text(record.get("value"))
    if len(text) > QUOTE_CHARS:
        text = text[:QUOTE_CHARS] + "…"
    url = web_url(record["uri"], record["author"])
    link = f" ({url})" if url else ""
    shown = f"[quote] @{author}: {text}{link}" if text else f"[quote] @{author}{link}"
    return [shown], {"id": record["uri"], "author": author, "text": text or None}


def _embed(embed) -> tuple[list[str], dict | None]:
    if not isinstance(embed, dict):
        return [], None
    kind = str(embed.get("$type", ""))
    if kind.endswith("recordWithMedia#view"):
        media = _media(embed["media"]) if isinstance(embed.get("media"), dict) else []
        holder = embed.get("record") if isinstance(embed.get("record"), dict) else {}
        lines, quoted = _quote(holder.get("record"))
        return media + lines, quoted
    if kind.endswith("record#view"):
        return _quote(embed.get("record"))
    return _media(embed), None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _item(post, kind, **extra) -> dict:
    record = post.get("record") if isinstance(post.get("record"), dict) else {}
    lines, quoted = _embed(post.get("embed"))
    text = "\n\n".join(part for part in (_text(record), "\n".join(lines)) if part) or None
    created = record.get("createdAt")
    author = post["author"]
    raw = {"kind": kind, "author_did": author["did"],
           "display_name": author.get("displayName") if isinstance(author.get("displayName"), str) else None,
           "langs": record.get("langs") if isinstance(record.get("langs"), list) else None,
           "labels": _labels(post) or None, **extra}
    if quoted:
        raw["quoted"] = quoted
    return env.item(id=post["uri"], url=web_url(post["uri"], author), author=_name(author),
                    published_at=created if isinstance(created, str) else None, title=None, text=text,
                    source=CHANNEL,
                    engagement={"likes": _count(post.get("likeCount")), "reposts": _count(post.get("repostCount")),
                                "replies": _count(post.get("replyCount")), "quotes": _count(post.get("quoteCount"))},
                    raw={k: v for k, v in raw.items() if v is not None})


def _parent_uri(record) -> str | None:
    reply = record.get("reply") if isinstance(record, dict) else None
    parent = reply.get("parent") if isinstance(reply, dict) else None
    uri = parent.get("uri") if isinstance(parent, dict) else None
    return uri if isinstance(uri, str) else None


# --- actions ----------------------------------------------------------------------------------------------

def _failed(action, input_, client, started, exc, notes):
    return env.envelope(CHANNEL, action, input_, BACKEND, error=env.error(exc.code, str(exc)),
                        meta={"attempts": [env.attempt(BACKEND, exc.code, client.requests_made,
                                                       env.elapsed_ms(started))], "notes": notes})


def run_read(args, ctx) -> dict:
    input_ = {"post": args.post, "replies": args.replies}
    if not 0 <= args.replies <= MAX_REPLIES:
        return env.usage(CHANNEL, "read", f"--replies must be between 0 and {MAX_REPLIES}, got {args.replies}")
    target = parse_post(args.post)
    if target is None:
        return env.usage(CHANNEL, "read", f"not a Bluesky post link: {args.post.strip()!r}; expected "
                         "bsky.app/profile/<handle>/post/<id> or at://<handle>/app.bsky.feed.post/<id>")
    actor, rkey = target
    started = time.monotonic()
    client = http.Client(min_interval=0, max_requests=1, transport=ctx.transport, sleep=ctx.sleep)
    notes = [SOURCE_NOTE]
    try:
        data = _get(client, "app.bsky.feed.getPostThread", {"uri": f"at://{actor}/{POSTS}/{rkey}",
                                                            "depth": THREAD_DEPTH if args.replies else 0,
                                                            "parentHeight": 0})
        items = _thread(data, args.replies, notes)
    except http.HttpError as exc:
        return _failed("read", input_, client, started, exc, notes)
    return env.envelope(CHANNEL, "read", input_, BACKEND, items, meta={
        "attempts": [env.attempt(BACKEND, "ok", client.requests_made, env.elapsed_ms(started))], "notes": notes})


def _thread(data, limit, notes) -> list[dict]:
    thread = data.get("thread")
    kind = str(thread.get("$type", "")) if isinstance(thread, dict) else ""
    if kind.endswith("#notFoundPost"):
        raise http.NotFound("Bluesky: post not found (deleted, or it never existed)")
    if kind.endswith("#blockedPost"):
        raise http.NotFound("Bluesky: the post is blocked (a block between its author and another account "
                            "hides it from readers who are not signed in)")
    post = thread.get("post") if isinstance(thread, dict) else None
    if not _is_post(post):
        raise http.HttpError("Bluesky returned an unexpected answer: no post in the thread")
    if _hidden(post):
        raise http.NotFound(f"Bluesky: {HIDDEN}")
    parent = web_url(_parent_uri(post.get("record")))
    first = _item(post, "post", **({"reply_to": parent} if parent else {}))
    if parent:
        notes.append(f"This post is a reply to {parent}; that post is not included.")
    if not limit:
        notes.append("Replies were not requested.")
        return [first]
    replies, unavailable, hidden = [], 0, 0
    children = thread.get("replies")
    stack = [(node, 1, post["uri"]) for node in reversed(children if isinstance(children, list) else [])]
    while stack:  # depth first, in the server's order: each reply is followed by its own replies
        node, depth, parent_id = stack.pop()
        view = node.get("post") if isinstance(node, dict) else None
        if not str(node.get("$type", "") if isinstance(node, dict) else "").endswith("#threadViewPost") \
                or not _is_post(view):
            unavailable += 1
            continue
        if _hidden(view):
            hidden += 1
        else:
            replies.append(_item(view, "reply", depth=depth, parent_id=parent_id))
        below = node.get("replies")
        stack.extend((child, depth + 1, view["uri"]) for child in reversed(below if isinstance(below, list) else []))
    selected = replies[:limit]
    count = first["engagement"]["replies"]
    reported = f"the post reports {count} replies" if count is not None else "the reply count is unknown"
    notes.append(f"Showing {len(selected)} of {len(replies)} replies fetched (up to {THREAD_DEPTH} levels deep; "
                 f"{reported}). Replies are in Bluesky's order, each followed by its own replies.")
    if unavailable:
        notes.append(f"Skipped {_replies(unavailable)} that were deleted or blocked, or unreadable.")
    if hidden:
        notes.append(f"Skipped {_replies(hidden)} whose author asked not to be shown to people who are not "
                     "signed in (!no-unauthenticated).")
    return [first, *selected]


def _replies(n) -> str:
    return f"{n} reply" if n == 1 else f"{n} replies"


def run_feed(args, ctx) -> dict:
    input_ = {"author": args.author, "limit": args.limit}
    if not 1 <= args.limit <= MAX_LIMIT:
        return env.usage(CHANNEL, "feed", f"--limit must be between 1 and {MAX_LIMIT}, got {args.limit}")
    actor = parse_actor(args.author)
    if actor is None:
        return env.usage(CHANNEL, "feed", f"not a Bluesky handle, DID or profile link: {args.author.strip()!r}")
    started = time.monotonic()
    client = http.Client(min_interval=0, max_requests=FEED_REQUESTS, transport=ctx.transport, sleep=ctx.sleep)
    notes = [SOURCE_NOTE]
    items, seen, hidden, own_hidden, skipped, cursor, error = [], set(), 0, 0, 0, None, None
    truncated = None
    while len(items) < args.limit and client.requests_made < FEED_REQUESTS:
        params = {"actor": actor, "filter": "posts_and_author_threads", "limit": max(args.limit, FEED_PAGE),
                  **({"cursor": cursor} if cursor else {"includePins": "true"})}
        try:
            data = _get(client, "app.bsky.feed.getAuthorFeed", params)
            feed = data.get("feed")
            if not isinstance(feed, list):
                raise http.HttpError("Bluesky returned an unexpected answer: no feed")
        except http.HttpError as exc:
            if not cursor:
                return _failed("feed", input_, client, started, exc, notes)
            notes.append(f"Reading older posts stopped at page {client.requests_made}: {exc}")
            error = env.error(exc.code, str(exc))
            break
        read = len(seen)
        page_hidden, page_own, page_skipped = _feed(feed, actor, args.limit, items, seen)
        hidden, own_hidden, skipped = hidden + page_hidden, own_hidden + page_own, skipped + page_skipped
        if own_hidden:  # the whole feed is refused: no point reading on
            break
        cursor = data.get("cursor") if isinstance(data.get("cursor"), str) else None
        if cursor and len(seen) == read and len(items) < args.limit:  # a page with nothing new to read
            notes.append(f"Stopped at page {client.requests_made} ({len(items)} posts): it brought no new posts.")
            truncated = "page_cap"
        if not cursor or len(seen) == read:  # the end of the feed, or a page of posts already read
            cursor = None
            break
    if own_hidden:  # the owner asked not to be shown: their reposts and pin go with them
        return _failed("feed", input_, client, started, http.NotFound(f"Bluesky: {HIDDEN}"), notes)
    if cursor and len(items) < args.limit and error is None:
        notes.append(f"Stopped after {FEED_REQUESTS} requests ({len(items)} posts): Bluesky returned fewer posts "
                     "per page than asked.")
        truncated = "page_cap"
    notes.append(f"Showing {len(items)} posts, newest first (the pinned post, if any, comes first). "
                 "A repost names its reposter in raw.repost_by; author is who wrote the post.")
    if hidden:
        noun = "post" if hidden == 1 else "posts"
        notes.append(f"Skipped {hidden} {noun} whose author asked not to be shown to people who are not signed in "
                     "(!no-unauthenticated).")
    if skipped:
        notes.append(f"Skipped {skipped} unreadable feed entries.")
        truncated = truncated or "entries_unreadable"
    outcome = error["code"] if error else "ok"
    return env.envelope(CHANNEL, "feed", input_, BACKEND, items, error=error, meta={
        "attempts": [env.attempt(BACKEND, outcome, client.requests_made, env.elapsed_ms(started))], "notes": notes,
        "truncated": truncated})


def _feed(feed, actor, limit, items, seen):
    """Adds a page's new posts to `items` (up to `limit`) and `seen`; returns (hidden, own hidden, skipped). Past the
    limit it only looks for the owner's own label: it refuses the whole feed wherever on the page it stands."""
    hidden, own_hidden, skipped = 0, 0, 0
    for entry in feed:
        full = len(items) == limit
        post = entry.get("post") if isinstance(entry, dict) else None
        if not _is_post(post):
            skipped += not full
            continue
        if post["uri"] in seen:
            continue
        seen.add(post["uri"])
        reason = entry.get("reason") if isinstance(entry.get("reason"), dict) else {}
        kind = str(reason.get("$type", ""))
        by = reason.get("by") if kind.endswith("#reasonRepost") and isinstance(reason.get("by"), dict) else None
        if _hidden(post) or (by is not None and _hidden({"author": by})):
            hidden += not full
            shown_by = by if by is not None and _hidden({"author": by}) else post["author"]
            own_hidden += actor in (shown_by.get("did"), shown_by.get("handle"))
            continue
        if full:
            continue
        extra = {}
        if kind.endswith("#reasonRepost"):
            extra["repost_by"] = _name(reason.get("by"))
        elif kind.endswith("#reasonPin"):
            extra["pinned"] = True
        context = entry.get("reply") if isinstance(entry.get("reply"), dict) else {}
        parent = context.get("parent")
        reply_to = web_url(parent.get("uri"), parent.get("author")) if isinstance(parent, dict) else None
        reply_to = reply_to or web_url(_parent_uri(post.get("record")))
        if reply_to:
            extra["reply_to"] = reply_to
        items.append(_item(post, "post", **extra))
    return hidden, own_hidden, skipped
