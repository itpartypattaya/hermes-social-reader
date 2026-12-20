"""`telegram read` and `telegram search`: public Telegram channels from their open web preview (t.me/s/<channel>)
and one post from its embed page (t.me/<channel>/<id>?embed=1). No account, no API key, no app.

Only channels whose owner keeps the web preview on: Telegram answers any other name (a private channel, a group,
a user, a channel with the preview off, or no such channel) with a redirect, which this plugin does not follow and
reports as not found. Media are named in the text, never downloaded. Requests go one after another with a pause,
at most PAGES pages per call.

Some posts ("rich messages") Telegram opens only in its app: the preview has their date and views but not their
content. Such a post is marked as not shown. For one post, its public page (t.me/<channel>/<id>) is read as well: the
page's description, made for link previews, holds the start of the post's text.
"""

import re
import time
from html.parser import HTMLParser
from urllib.parse import urlencode

from rsrc import envelope as env
from rsrc import http

CHANNEL = "telegram"
BACKEND = "t.me-preview"
BASE = "https://t.me"
MAX_LIMIT, DEFAULT_LIMIT = 100, 20
PAGES = 5
PAGE_PAUSE = 1.0  # seconds between pages of one call
NOT_SHOWN = "[media the web preview does not show]"
HIDDEN = "[post not shown: Telegram opens it only in its app]"
FROM_PREVIEW = "[text from the post's link preview, about the first 1000 characters; the whole post opens in Telegram]"

_NAME = re.compile(r"[a-z][a-z0-9_]{2,30}[a-z0-9]", re.ASCII)  # usernames: 5-32 characters, collectible ones 4
_LINK = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/(.*)$", re.IGNORECASE)
_PLAIN = re.compile(r"^@?([^/\s]+)(?:/(\d+))?$")
_VIEWS = re.compile(r"(\d{1,15}(?:\.\d{1,6})?)([KMB]?)", re.ASCII)
_VOID = {"br", "img", "input", "meta", "link", "hr", "source", "wbr", "area", "base", "col", "embed", "param", "track"}
_SKIP = {"script", "style"}
# The "not supported" block inside these is the browser's fallback for a medium already named, not a hidden one.
_FALLBACK_HOSTS = ("media_not_supported_cont", "tgme_widget_message_video_player", "tgme_widget_message_roundvideo_player",
                   "tgme_widget_message_voice_player", "tgme_widget_message_sticker_wrap")
INVITE = ("Telegram invite links (t.me/+..., t.me/joinchat/...) open private chats, which this plugin does not "
          "read; give a public channel's name")
PRIVATE = "links to private channels (t.me/c/...) cannot be read without an account; give a public channel's name"


def register(subparsers, read=None, search=None) -> None:
    parser = subparsers.add_parser("telegram", help="public Telegram channels from their web preview")
    actions = parser.add_subparsers(dest="telegram_action", metavar="ACTION", required=True)
    p = actions.add_parser("read", help="a channel's latest posts, or one post")
    p.add_argument("target", help="channel, @channel, t.me/channel or t.me/channel/<post>")
    p.add_argument("--limit", type=int, help=f"posts, 1-{MAX_LIMIT} (default {DEFAULT_LIMIT}); channels only")
    p.add_argument("--before", type=int, help="start below this post number; channels only")
    p.set_defaults(run=read or run_read, action="read")
    p = actions.add_parser("search", help="a channel's posts with these words")
    # dest "in_channel": "channel" is where the parser keeps the source's name ("telegram")
    p.add_argument("in_channel", metavar="channel", help="channel, @channel or t.me/channel")
    p.add_argument("words")
    p.add_argument("--limit", type=int, help=f"posts, 1-{MAX_LIMIT} (default {DEFAULT_LIMIT})")
    p.set_defaults(run=search or run_search, action="search")


# --- input ------------------------------------------------------------------------------------------------

def _refusal(value: str) -> str | None:
    link = _LINK.match(value.strip())
    rest = link.group(1) if link else value.strip()
    if rest.startswith("+") or rest.lower().startswith("joinchat/"):
        return INVITE
    if rest.lower().startswith("c/"):
        return PRIVATE
    return None


def parse_target(value: str) -> tuple[str, int | None] | None:
    """(channel, post number or None) from a name, @name, t.me link (also /s/ and telegram.me) or `name/123`."""
    value = value.strip()
    link = _LINK.match(value)
    if link:
        path = link.group(1).split("?", 1)[0].split("#", 1)[0].rstrip("/")
        parts = path.split("/")
        if parts and parts[0].lower() == "s":
            parts = parts[1:]
        if not 1 <= len(parts) <= 2:
            return None
        name, post = parts[0], parts[1] if len(parts) == 2 else None
    else:
        plain = _PLAIN.match(value)
        if not plain:
            return None
        name, post = plain.groups()
    name = name.lower()
    if not _NAME.fullmatch(name) or "__" in name:
        return None
    if post is None:
        return name, None
    if not post.isdecimal() or int(post) < 1:
        return None
    return name, int(post)


def views(value: str) -> int | None:
    """Telegram's shortened counts as numbers: "1.2K" -> 1200, "4.93M" -> 4930000."""
    match = _VIEWS.fullmatch(value.strip().replace(",", ""))
    if not match:
        return None
    number, suffix = match.groups()
    return round(float(number) * {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[suffix])


# --- the page ---------------------------------------------------------------------------------------------

class _Post:
    def __init__(self, post_id, service):
        self.id, self.service = post_id, service
        self.text, self.anchor = [], None
        self.channel_title = self.author = self.date = self.views = None
        self.forwarded, self.forwarded_from, self.forwarded_url, self.reply_to = False, None, None, None
        self.media, self.documents = [], []  # documents: one title per file
        self.card = None  # [href, title, site]
        self.poll, self.option = None, None

    @property
    def hidden(self) -> bool:
        """Telegram shows nothing of this post but a notice to open the app (on a post with text or other media the
        same notice stands for one medium)."""
        return (bool(self.media) and all(m == NOT_SHOWN for m in self.media) and not self.documents
                and self.poll is None and not "".join(self.text).strip())


class Page(HTMLParser):
    """The posts of a t.me/s/ page or an embed page, and the page's own markers."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []  # (tag, classes, attributes)
        self.posts, self.post, self.post_depth = [], None, None
        self.history = False
        self.error = None
        self.older = None  # the post number an older page starts below, when the page links one
        self.description = self.about = None  # the page's link-preview text; the "channel/post" it is a page of

    def _inside(self, name) -> bool:
        return any(name in classes for _, classes, _ in self.stack)

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        classes = set(a.get("class", "").split())
        if tag not in _VOID:
            self.stack.append((tag, classes, a))
        if "tgme_channel_history" in classes:
            self.history = True
        if "tme_messages_more" in classes and a.get("data-before", "").isdecimal():
            self.older = int(a["data-before"])
        if "tgme_widget_message_error" in classes:
            self.error = ""
        if tag == "meta" and a.get("property") == "og:description":
            self.description = a.get("content", "")
        if a.get("data-telegram-post"):
            self.about = a["data-telegram-post"]
        if a.get("data-post") and "tgme_widget_message" in classes:
            if self.post is not None:  # the previous post was never closed: keep what it has
                self._finish_post()
            number = a["data-post"].rsplit("/", 1)[-1]
            self.post = _Post(int(number) if number.isdecimal() else None, "service_message" in classes)
            self.post_depth = len(self.stack)
            return
        post = self.post
        if post is None:
            return
        if self._inside("tgme_widget_message_reply"):
            if tag == "a" and "tgme_widget_message_reply" in classes:
                post.reply_to = a.get("href") or None
            return
        in_text = self._inside("tgme_widget_message_text")
        if in_text and tag == "br":
            (post.anchor or post.text).append("\n")
        elif in_text and tag == "a":
            self._flush_anchor()  # a link opened inside an unclosed one
            post.anchor = [a.get("href", "")]
        elif tag == "time" and self._inside("tgme_widget_message_date") and a.get("datetime"):
            post.date = a["datetime"]
        elif "tgme_widget_message_forwarded_from" in classes:
            post.forwarded = True
        elif tag == "a" and "tgme_widget_message_forwarded_from_name" in classes:
            post.forwarded_url = a.get("href") or None
        elif tag == "a" and "tgme_widget_message_link_preview" in classes:
            post.card = [a.get("href", ""), "", ""]
        elif "tgme_widget_message_photo_wrap" in classes:
            post.media.append("[photo]")
        elif "tgme_widget_message_video_player" in classes:
            post.media.append("[video]")
        elif "tgme_widget_message_roundvideo_player" in classes:
            post.media.append("[video message]")
        elif "tgme_widget_message_voice_player" in classes:
            post.media.append("[voice message]")
        elif "tgme_widget_message_sticker_wrap" in classes:
            post.media.append("[sticker]")
        elif "tgme_widget_message_location_wrap" in classes:
            post.media.append("[location]")
        elif "tgme_widget_message_document_wrap" in classes:
            post.documents.append("")
        elif "message_media_not_supported" in classes and not any(map(self._inside, _FALLBACK_HOSTS)):
            post.media.append(NOT_SHOWN)
        elif "tgme_widget_message_poll" in classes:
            post.poll = {"question": "", "options": [], "voters": None}
        elif "tgme_widget_message_poll_option" in classes and post.poll is not None:
            post.option = {"text": "", "percent": ""}
            post.poll["options"].append(post.option)

    def _flush_anchor(self):
        post = self.post
        if post is not None and post.anchor is not None:
            href, shown = post.anchor[0], "".join(post.anchor[1:])
            post.anchor = None
            post.text.append(_link(shown, href))

    def _finish_post(self):
        self._flush_anchor()
        self.posts.append(self.post)
        self.post = None

    def handle_endtag(self, tag):
        if tag in _VOID or all(open_tag != tag for open_tag, _, _ in self.stack):
            return  # a stray closing tag: nothing of ours to close
        while self.stack:
            open_tag, _, _ = self.stack.pop()
            if open_tag == "a":
                self._flush_anchor()
            if self.post is not None and len(self.stack) < self.post_depth:
                self._finish_post()
            if open_tag == tag:
                break
            # a tag left open inside: close it too (the loop goes on to the matching one)

    def handle_data(self, data):
        if self.stack and self.stack[-1][0] in _SKIP:
            return
        if self.error is not None and self._inside("tgme_widget_message_error"):
            self.error += data
        post = self.post
        if post is None or self._inside("tgme_widget_message_reply"):
            return
        if self._inside("tgme_widget_message_text"):
            (post.anchor if post.anchor is not None else post.text).append(data)
        elif self._inside("tgme_widget_message_owner_name"):
            post.channel_title = (post.channel_title or "") + data
        elif self._inside("tgme_widget_message_from_author"):
            post.author = (post.author or "") + data
        elif self._inside("tgme_widget_message_views"):
            post.views = (post.views or "") + data
        elif self._inside("tgme_widget_message_forwarded_from_name"):
            post.forwarded_from = (post.forwarded_from or "") + data
        elif self._inside("tgme_widget_message_document_title") and post.documents:
            post.documents[-1] += data
        elif post.card is not None and self._inside("link_preview_title"):
            post.card[1] += data
        elif post.card is not None and self._inside("link_preview_site_name"):
            post.card[2] += data
        elif post.poll is not None and self._inside("tgme_widget_message_poll_question"):
            post.poll["question"] += data
        elif post.option is not None and self._inside("tgme_widget_message_poll_option_text"):
            post.option["text"] += data
        elif post.option is not None and self._inside("tgme_widget_message_poll_option_percent"):
            post.option["percent"] += data
        elif post.poll is not None and self._inside("tgme_widget_message_voters"):
            post.poll["voters"] = (post.poll["voters"] or "") + data

    def close(self):
        super().close()
        if self.post is not None:  # a page cut off inside a post
            self._finish_post()


def _link(shown: str, href: str) -> str:
    """A link in a post as its full address: Telegram shows some as words ("1", "here") or a mention."""
    shown = shown.replace("\xa0", " ")
    if not href.startswith(("https://", "http://")):
        return shown  # a hashtag search on the page itself, or a tg: link
    core = shown.strip()
    before, after = shown[:len(shown) - len(shown.lstrip())], shown[len(shown.rstrip()):]
    bare = href.split("://", 1)[1]
    if core in (href, bare, bare.rstrip("/")):
        return before + href + after
    if core.startswith("@") and href.lower().rstrip("/") == f"https://t.me/{core[1:].lower()}":
        return shown
    return f"{before}{core} ({href}){after}"


def _clean(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\xa0", " ").split("\n")]
    return "\n".join(lines).strip()


def _iso(stamp):
    return stamp.replace("+00:00", "Z") if isinstance(stamp, str) and stamp else None


def _item(post: _Post, channel: str, preview: str | None = None) -> dict:
    """`preview`: the link-preview text of a hidden post."""
    parts, media = [], [] if post.hidden else post.media
    if post.forwarded:
        name = (post.forwarded_from or "").strip()
        parts.append(f"[forwarded from {name}]" if name else "[forwarded]")
    if post.hidden:
        parts += [FROM_PREVIEW, preview] if preview else [HIDDEN]
    parts += media
    for title in (d.strip() for d in post.documents):
        parts.append(f"[file: {title}]" if title else "[file]")
    body = _clean("".join(post.text))
    if body:
        parts.append(body)
    raw = {"kind": "service" if post.service else "post", "channel": channel,
           "channel_title": (post.channel_title or "").strip() or None}
    if post.poll is not None:
        options = [{"text": o["text"].strip(), "percent": o["percent"].strip() or None} for o in post.poll["options"]]
        lines = [f"Poll: {post.poll['question'].strip()}"]
        lines += [f"- {o['text']} ({o['percent']})" if o["percent"] else f"- {o['text']}" for o in options]
        parts.append("\n".join(lines))
        raw["poll"] = {"question": post.poll["question"].strip(), "options": options,
                       "voters": views(post.poll["voters"]) if post.poll["voters"] else None}
    if post.card and post.card[0].startswith(("https://", "http://")):
        title = post.card[1].strip() or post.card[2].strip()
        parts.append(f"[link card] {title}: {post.card[0]}" if title else f"[link card] {post.card[0]}")
    if post.forwarded:
        raw["forwarded"] = True
        if (post.forwarded_from or "").strip():
            raw["forwarded_from"] = post.forwarded_from.strip()
        if post.forwarded_url:
            raw["forwarded_from_url"] = post.forwarded_url
    if post.reply_to:
        raw["reply_to"] = post.reply_to
    if media or post.documents:
        raw["media"] = [*media, *(["[file]"] * len(post.documents))]
    return env.item(id=f"{channel}/{post.id}", url=f"{BASE}/{channel}/{post.id}",
                    author=(post.author or "").strip() or channel, published_at=_iso(post.date), title=None,
                    text="\n\n".join(parts) or None, source=CHANNEL,
                    engagement={"views": views(post.views) if post.views else None}, raw=raw)


# --- requests ---------------------------------------------------------------------------------------------

def _fetch(client, url) -> Page:
    status, headers, body = client.request_with_headers("GET", url, {"Accept": "text/html"})
    if 300 <= status < 400 or status == 404:
        raise http.NotFound("Telegram has no public channel with an open web preview under this name (it may not "
                            "exist, be private, be a group or a user, or have its preview turned off)")
    if status == 429:
        wait = headers.get("Retry-After") if hasattr(headers, "get") else None
        after = f" (retry after {wait} s)" if isinstance(wait, str) and wait.isdecimal() else ""
        raise http.RateLimited(f"Telegram rate limit (HTTP 429){after}; stopped without retrying")
    if status == 401:
        raise http.AuthError("Telegram asked to sign in (HTTP 401)")
    if status == 403:
        raise http.Blocked("Telegram refused access (HTTP 403)")
    if status != 200:  # t.me answers with HTML pages: an error page is a failed answer, not a refusal
        raise http.HttpError(f"Telegram returned HTTP {status}")
    page = Page()
    page.feed(body.decode("utf-8", "replace"))
    page.close()
    return page


LAYOUT = "Telegram's page layout changed: no post list where it should be; this plugin needs an update"


def _envelope(action, input_, items, client, started, notes, error=None, hidden=False):
    """`hidden`: some posts were not shown, so the gate marks the answer partial."""
    outcome = error["code"] if error else "ok"
    return env.envelope(CHANNEL, action, input_, BACKEND, items, error=error, meta={
        "attempts": [env.attempt(BACKEND, outcome, client.requests_made, env.elapsed_ms(started))], "notes": notes,
        "truncated": "post_text" if hidden else None})


def _link_preview(client, channel, post_id) -> str | None:
    """The text of a post's link preview, or None. For a post it does not have, Telegram answers with the channel's
    description: only a page that names this very post counts."""
    try:
        page = _fetch(client, f"{BASE}/{channel}/{post_id}")
    except http.NotFound:
        return None
    if (page.about or "").lower() != f"{channel}/{post_id}":
        return None
    return _clean(page.description or "") or None


def _list(client, channel, limit, before, query, notes):
    """(posts newest first, whether some were not shown, error or None) from up to PAGES pages of t.me/s/<channel>,
    going to older pages. A failure after the first page keeps what was read and is returned with it."""
    items, hidden, error = [], [], None
    seen, pages, more = set(), 0, False
    while len(items) < limit and pages < PAGES:
        params = {**({"q": query} if query else {}), **({"before": before} if before else {})}
        try:
            page = _fetch(client, f"{BASE}/s/{channel}" + (f"?{urlencode(params)}" if params else ""))
            if not page.history:
                raise http.HttpError(LAYOUT)
        except http.HttpError as exc:
            if not pages:
                raise
            notes.append(f"Reading older posts stopped at page {pages + 1}: {exc}")
            error = env.error(exc.code, str(exc))
            break
        pages += 1
        posts = [p for p in page.posts if p.id is not None and p.id not in seen and (before is None or p.id < before)]
        if not posts:
            break
        for post in sorted(posts, key=lambda p: p.id, reverse=True):
            seen.add(post.id)
            if len(items) < limit:
                items.append(_item(post, channel))
                if post.hidden:
                    hidden.append(str(post.id))
        older = page.older
        more = older is not None and older >= 1 and older <= min(p.id for p in posts)
        if not more:  # no older page (the channel's first post is in), or a link that would not go back
            break
        before = older
    if pages == PAGES and more and len(items) < limit:
        hint = "" if query else f"; ask with --before {before} for older ones"
        notes.append(f"Stopped after {PAGES} pages ({len(items)} posts){hint}.")
    if hidden:
        notes.append(f"{len(hidden)} of {len(items)} posts were not read: Telegram's web preview does not show them "
                     f"({', '.join(hidden)}). Read one by its link to get the start of its text.")
    return items, bool(hidden), error


def _check_limit(action, limit):
    if limit is not None and not 1 <= limit <= MAX_LIMIT:
        return env.usage(CHANNEL, action, f"--limit must be between 1 and {MAX_LIMIT}, got {limit}")
    return None


def run_read(args, ctx) -> dict:
    refusal = _refusal(args.target)
    if refusal:
        return env.usage(CHANNEL, "read", refusal)
    target = parse_target(args.target)
    if target is None:
        return env.usage(CHANNEL, "read", f"not a public Telegram channel or post link: {args.target.strip()!r}")
    channel, post_id = target
    if post_id is not None and (args.limit is not None or args.before is not None):
        return env.usage(CHANNEL, "read", "--limit and --before apply to a channel, not to one post")
    if (bad := _check_limit("read", args.limit)) is not None:
        return bad
    if args.before is not None and args.before < 1:
        return env.usage(CHANNEL, "read", f"--before must be a post number (1 or more), got {args.before}")
    input_ = {"channel": channel, "post": post_id, "limit": args.limit, "before": args.before}
    started = time.monotonic()
    client = http.Client(min_interval=PAGE_PAUSE, max_requests=PAGES, transport=ctx.transport, sleep=ctx.sleep)
    notes = ["Read from the channel's public web preview on t.me."]
    try:
        if post_id is not None:
            page = _fetch(client, f"{BASE}/{channel}/{post_id}?embed=1")
            if page.error is not None:
                raise http.NotFound(f"Telegram: {page.error.strip() or 'post not found'} ({channel}/{post_id})")
            posts = [p for p in page.posts if p.id == post_id]
            if not posts:
                raise http.HttpError(LAYOUT)
        else:
            items, hidden, error = _list(client, channel, args.limit or DEFAULT_LIMIT, args.before, None, notes)
            notes.append("Posts are newest first.")
            return _envelope("read", input_, items, client, started, notes, error, hidden)
    except http.HttpError as exc:
        return _envelope("read", input_, [], client, started, notes, env.error(exc.code, str(exc)))
    post, preview, error = posts[0], None, None
    if post.hidden:
        try:
            preview = _link_preview(client, channel, post_id)
        except http.HttpError as exc:
            error = env.error(exc.code, str(exc))
        notes.append("Telegram's web preview does not show this post. The text comes from its link preview: it may "
                     "stop early, links and formatting are lost, hidden text is replaced with dots. Do not present "
                     "it as the whole post." if preview else
                     "Telegram's web preview does not show this post: it was not read.")
    return _envelope("read", input_, [_item(post, channel, preview)], client, started, notes, error, post.hidden)


def run_search(args, ctx) -> dict:
    refusal = _refusal(args.in_channel)
    if refusal:
        return env.usage(CHANNEL, "search", refusal)
    target = parse_target(args.in_channel)
    if target is None or target[1] is not None:
        return env.usage(CHANNEL, "search", f"search takes a channel (name, @name or t.me link), got "
                         f"{args.in_channel.strip()!r}")
    words = " ".join(args.words.split())
    if not words:
        return env.usage(CHANNEL, "search", "give the words to search for")
    if (bad := _check_limit("search", args.limit)) is not None:
        return bad
    channel = target[0]
    input_ = {"channel": channel, "words": words, "limit": args.limit}
    started = time.monotonic()
    client = http.Client(min_interval=PAGE_PAUSE, max_requests=PAGES, transport=ctx.transport, sleep=ctx.sleep)
    notes = ["Searched the channel's public web preview on t.me (Telegram's own search of this channel)."]
    try:
        items, hidden, error = _list(client, channel, args.limit or DEFAULT_LIMIT, None, words, notes)
    except http.HttpError as exc:
        return _envelope("search", input_, [], client, started, notes, env.error(exc.code, str(exc)))
    notes.append("Posts are newest first.")
    return _envelope("search", input_, items, client, started, notes, error, hidden)

