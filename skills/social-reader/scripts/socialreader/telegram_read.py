"""`telegram read` and `telegram search`: public Telegram channels from their open web preview (t.me/s/<channel>)
and one post from its embed page (t.me/<channel>/<id>?embed=1). `telegram comments`: a post and its comments from
Telegram's discussion widget (the embed page with `discussion=1`). No account, no API key, no app.

Only channels whose owner keeps the web preview on: Telegram answers any other name (a private channel, a group,
a user, a channel with the preview off, or no such channel) with a redirect, which this plugin does not follow and
reports as not found. Media are named in the text, never downloaded. Requests go one after another with a pause,
at most PAGES pages per call.

Some posts ("rich messages") Telegram opens only in its app: the preview has their date and views but not their
content. Such a post is marked as not shown. For one post, its public page (t.me/<channel>/<id>) is read as well: the
page's description, made for link previews, holds the start of the post's text.

The widget shows at most its 100 latest comments, or those around one comment. It answers with HTTP 200 and a phrase
when there are none or the discussion is closed, and with some other comments when the asked one does not exist.
Every comment carries a hidden copy of its author and text (a template for answering it), and an answer also quotes
the comment it answers: both are skipped.
"""

import argparse
import re
import time
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode

from rsrc import envelope as env
from rsrc import http

from socialreader import telegram_service as service

CHANNEL = "telegram"
BACKEND = "t.me-preview"
COMMENTS_BACKEND = "t.me-discussion"
BASE = "https://t.me"
MAX_LIMIT, DEFAULT_LIMIT = 100, 20
PAGES = 5
PAGE_PAUSE = 1.0  # seconds between pages of one call
NOT_SHOWN = "[media the web preview does not show]"
HIDDEN = "[post not shown: Telegram opens it only in its app]"
HIDDEN_COMMENT = "[comment not shown: Telegram opens it only in its app]"
NO_COMMENTS = "Be the first to add a comment"  # the widget's phrases for a post without comments
NO_DISCUSSION = "Discussion is not available at the moment."
FROM_PREVIEW = "[text from the post's link preview, about the first 1000 characters; the whole post opens in Telegram]"

_NAME = re.compile(r"[a-z][a-z0-9_]{2,30}[a-z0-9]", re.ASCII)  # usernames: 5-32 characters, collectible ones 4
_LINK = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/(.*)$", re.IGNORECASE)
_PLAIN = re.compile(r"^@?([^/\s]+)(?:/(\d+))?$")
_VIEWS = re.compile(r"(\d{1,15}(?:\.\d{1,6})?)([KMB]?)", re.ASCII)
_VOID = {"br", "img", "input", "meta", "link", "hr", "source", "wbr", "area", "base", "col", "embed", "param", "track"}
_SKIP = {"script", "style"}
_COMMENTS_COUNT = re.compile(r'"comments_cnt":(\d{1,9})\b', re.ASCII)
# The "not supported" block inside these is the browser's fallback for a medium already named, not a hidden one.
_FALLBACK_HOSTS = ("media_not_supported_cont", "tgme_widget_message_video_player", "tgme_widget_message_roundvideo_player",
                   "tgme_widget_message_voice_player", "tgme_widget_message_sticker_wrap")
INVITE = ("Telegram invite links (t.me/+..., t.me/joinchat/...) open private chats, which this plugin does not "
          "read; give a public channel's name")
_MEMBERS = re.compile(r"\d[\d\s]*\s+members?\b", re.ASCII)  # a group's line on its t.me page: "18 161 members, ..."
NO_GROUP = ("Telegram has no public channel with an open web preview and no public group under this name (it may not "
            "exist, be private, be a user or a bot, or be a channel with its preview turned off)")
GROUPS_OFF = ("; public groups are read only when `telegram_groups` is on in this plugin's settings, and it is off")
OTHER_CHANNEL = ("Telegram answered with a page of {}, not of {}: nothing from it is shown. If it is the same channel "
                 "under another name, ask for it by that name")
PRIVATE = "links to private channels (t.me/c/...) cannot be read without an account; give a public channel's name"


class _Mismatch(http.HttpError):
    code = "url_mismatch"


def register(subparsers, read=None, search=None, comments=None) -> None:
    parser = subparsers.add_parser("telegram", help="public Telegram channels from their web preview")
    actions = parser.add_subparsers(dest="telegram_action", metavar="ACTION", required=True)
    p = actions.add_parser("read", help="a channel's latest posts, or one post")
    p.add_argument("target", help="channel, @channel, t.me/channel or t.me/channel/<post>")
    p.add_argument("--limit", type=int, help=f"posts, 1-{MAX_LIMIT} (default {DEFAULT_LIMIT}); channels only")
    p.add_argument("--before", type=int, help="start below this post number; channels only")
    _internal(p, groups=True)
    p.set_defaults(run=read or run_read, action="read")
    p = actions.add_parser("search", help="a channel's posts with these words")
    # dest "in_channel": "channel" is where the parser keeps the source's name ("telegram")
    p.add_argument("in_channel", metavar="channel", help="channel, @channel or t.me/channel")
    p.add_argument("words")
    p.add_argument("--limit", type=int, help=f"posts, 1-{MAX_LIMIT} (default {DEFAULT_LIMIT})")
    _internal(p)
    p.set_defaults(run=search or run_search, action="search")
    p = actions.add_parser("comments", help="a channel's post with its comments")
    p.add_argument("target", help="t.me/channel/<post>, or a link to one comment (...?comment=<number>)")
    p.add_argument("--limit", type=int, help=f"comments, 1-{MAX_LIMIT} (default {DEFAULT_LIMIT})")
    p.set_defaults(run=comments or run_comments, action="comments")


def _internal(parser, groups=False):
    """Flags only the gate gives, from the user's settings and its pauses; the agent cannot (they are not in its table)."""
    parser.add_argument("--service", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--service-paused", help=argparse.SUPPRESS)
    if groups:
        parser.add_argument("--groups", action="store_true", help=argparse.SUPPRESS)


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
    """(channel, post number or None) from a name, @name, t.me link (also /s/ and telegram.me) or `name/123`. A link to
    a message in a group's topic (t.me/group/<topic>/<message>) names the message: its number is the group's own."""
    value = value.strip()
    link = _LINK.match(value)
    if link:
        path = link.group(1).split("?", 1)[0].split("#", 1)[0].rstrip("/")
        parts = path.split("/")
        if parts and parts[0].lower() == "s":
            parts = parts[1:]
        if len(parts) == 3 and re.fullmatch(r"[0-9]{1,18}", parts[1]):
            parts = [parts[0], parts[2]]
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
    if not post.isdecimal() or len(post) > 18 or int(post) < 1:
        return None
    return name, int(post)


def split_comment(value: str) -> tuple[str, str | None]:
    """(the post's part of a link, the value of its `comment` parameter or None): t.me/channel/5?comment=7.
    Several `comment` parameters come joined, which is no comment's number."""
    base, _, query = value.strip().partition("#")[0].partition("?")
    found = parse_qs(query, keep_blank_values=True).get("comment")
    return base, ",".join(found) if found else None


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
        self.channel = None  # the channel the page names for a post ("name/123"), lower case
        self.text, self.anchor = [], None
        self.channel_title = self.author = self.date = self.views = None
        self.forwarded, self.forwarded_from, self.forwarded_url, self.reply_to = False, None, None, None
        # who wrote a comment or a message of a group; None: the page has no place for a name, "": the place is empty
        self.person = self.person_url = None
        self.is_comment, self.reply_to_id = False, None  # in the discussion widget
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
        self.nothing = self.comments = None  # the discussion widget: its phrase instead of comments; their number
        self.extra = None  # a t.me profile page: "N members", "N subscribers", "N monthly users"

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
        if "tme_no_messages_found" in classes:
            self.nothing = ""
        if "tgme_page_extra" in classes:
            self.extra = ""
        number = a.get("data-post") or a.get("data-post-id")  # a post, or a comment in the discussion widget
        if number and "tgme_widget_message" in classes:
            if self.post is not None:  # the previous post was never closed: keep what it has
                self._finish_post()
            owner, _, number = number.rpartition("/")
            self.post = _Post(int(number) if number.isdecimal() else None, "service_message" in classes)
            self.post.channel = owner.lower() or None
            self.post.is_comment = not a.get("data-post")
            self.post_depth = len(self.stack)
            return
        post = self.post
        if post is None:
            return
        if self._inside("tgme_widget_message_reply"):
            if tag == "a" and "tgme_widget_message_reply" in classes:
                post.reply_to = a.get("href") or None
            elif "tgme_widget_message_reply" in classes:
                post.reply_to_id = a.get("data-reply-to") or None
            return
        if self._inside("tgme_widget_message_reply_template"):
            return
        in_text = self._inside("tgme_widget_message_text")
        if in_text and tag == "br":
            (post.anchor or post.text).append("\n")
        elif in_text and tag == "a":
            self._flush_anchor()  # a link opened inside an unclosed one
            post.anchor = [a.get("href", "")]
        elif tag == "time" and self._inside("tgme_widget_message_date") and a.get("datetime"):
            post.date = a["datetime"]
        elif "tgme_widget_message_author_name" in classes:
            post.person, post.person_url = "", a.get("href") or None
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
            if self.stack[-1][0] == "script" and (count := _COMMENTS_COUNT.search(data)):
                self.comments = int(count[1])
            return
        if self.error is not None and self._inside("tgme_widget_message_error"):
            self.error += data
        if self.nothing is not None and self._inside("tme_no_messages_found"):
            self.nothing += data
        if self.extra is not None and self._inside("tgme_page_extra"):
            self.extra += data
        post = self.post
        if (post is None or self._inside("tgme_widget_message_reply")
                or self._inside("tgme_widget_message_reply_template")):
            return
        if self._inside("tgme_widget_message_text"):
            (post.anchor if post.anchor is not None else post.text).append(data)
        elif self._inside("tgme_widget_message_owner_name"):
            post.channel_title = (post.channel_title or "") + data
        elif self._inside("tgme_widget_message_from_author"):
            post.author = (post.author or "") + data
        elif self._inside("tgme_widget_message_author_name"):
            post.person = (post.person or "") + data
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


def _item(post: _Post, channel: str, instead: list | None = None) -> dict:
    """`instead`: what stands for a hidden post's content (a mark and a text from elsewhere)."""
    parts, media = [], [] if post.hidden else post.media
    if post.forwarded:
        name = (post.forwarded_from or "").strip()
        parts.append(f"[forwarded from {name}]" if name else "[forwarded]")
    if post.hidden:
        parts += instead or [HIDDEN]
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
    username = _LINK.match(post.person_url or "")
    if username and _NAME.fullmatch(username[1].lower()):
        raw["author_username"] = username[1]
    if media or post.documents:
        raw["media"] = [*media, *(["[file]"] * len(post.documents))]
    return env.item(id=f"{channel}/{post.id}", url=f"{BASE}/{channel}/{post.id}",
                    author=((post.author or "").strip() or channel) if post.person is None else post.person.strip() or None, published_at=_iso(post.date), title=None,
                    text="\n\n".join(parts) or None, source=CHANNEL,
                    engagement={"views": views(post.views) if post.views else None}, raw=raw)


def _comment(post: _Post, channel: str, post_id: int) -> dict:
    item = _item(post, channel)
    key = f"{channel}/{post_id}"
    item["id"], item["url"] = f"{key}?comment={post.id}", f"{BASE}/{key}?comment={post.id}"
    item["author"], item["engagement"] = (post.person or "").strip() or None, None
    if post.hidden:
        item["text"] = item["text"].replace(HIDDEN, HIDDEN_COMMENT)
    item["raw"] = {"kind": "comment", "post_id": key, "reply_to_id": post.reply_to_id,
                   **{k: v for k, v in item["raw"].items() if k not in ("kind", "channel", "channel_title")}}
    return item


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


def _envelope(action, input_, items, client, started, notes, error=None, truncated=None, more=()):
    """`truncated`: what makes the gate mark the answer partial, if anything. `more`: the service's attempt."""
    outcome = error["code"] if error else "ok"
    return env.envelope(CHANNEL, action, input_, BACKEND, items, error=error, meta={
        "attempts": [env.attempt(BACKEND, outcome, client.requests_made, env.elapsed_ms(started)), *more],
        "notes": notes, "truncated": truncated})


def _own(posts, channel) -> None:
    """Every post of a page names its owner: a page of anyone but the asked channel is not an answer about it."""
    for post in posts:
        if post.channel != channel:
            raise _Mismatch(OTHER_CHANNEL.format(post.channel if _NAME.fullmatch(post.channel or "") else "another one",
                                                 channel))


def _embedded(client, channel, post_id) -> _Post:
    page = _fetch(client, f"{BASE}/{channel}/{post_id}?embed=1")
    if page.error is not None:
        raise http.NotFound(f"Telegram: {page.error.strip() or 'post not found'} ({channel}/{post_id})")
    for post in page.posts:
        if post.id == post_id:
            _own([post], channel)
            return post
    raise http.HttpError(LAYOUT)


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
    """(posts newest first, [(place, post)] of those the preview does not show, error or None, whether older posts were
    left unread) from up to PAGES pages of t.me/s/<channel>, going to older pages. A failure after the first page keeps
    what was read and is returned with it."""
    items, hidden, error = [], [], None
    seen, pages, more = set(), 0, False
    while len(items) < limit and pages < PAGES:
        params = {**({"q": query} if query else {}), **({"before": before} if before else {})}
        try:
            page = _fetch(client, f"{BASE}/s/{channel}" + (f"?{urlencode(params)}" if params else ""))
            if not page.history:
                raise http.HttpError(LAYOUT)
            _own(page.posts, channel)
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
                if post.hidden:
                    hidden.append((len(items), post))
                items.append(_item(post, channel))
        older = page.older
        more = older is not None and older >= 1 and older <= min(p.id for p in posts)
        if not more:  # no older page (the channel's first post is in), or a link that would not go back
            break
        before = older
    capped = pages == PAGES and more and len(items) < limit
    if capped:
        hint = "" if query else f"; ask with --before {before} for older ones"
        notes.append(f"Stopped after {PAGES} pages ({len(items)} posts){hint}.")
    return items, hidden, error, capped


def _from_service(ctx, args, channel, posts, notes, more) -> tuple[dict, int | None]:
    """({post number: (text, whether whole)}, the lowest number asked) from one request to tg.i-c-a.su for hidden posts.
    Nothing when the service is off, paused or of no help: the reason goes to `notes`, the attempt to `more`. A name t.me
    did not show as this very channel's is never sent: the service bans a wrong name from the first time."""
    numbers = [p.id for p in posts]
    if not numbers or not args.service or any(p.channel != channel for p in posts):
        return {}, None
    if service.bot_name(channel):
        notes.append(service.BOT_NAME + ".")
        return {}, None
    if args.service_paused:
        notes.append(f"{service.BACKEND} was not asked: it is paused until {args.service_paused} after it refused.")
        return {}, None
    top = max(numbers)
    limit = min(service.MAX_LIMIT, top - min(numbers) + 1)
    client, started, found = service.client(ctx), time.monotonic(), {}
    try:
        data = service.fetch(client, channel, limit, top)
    except http.HttpError as exc:
        more.append(service.attempt(exc.code, client, env.elapsed_ms(started), getattr(exc, "pause", None)))
        notes.append(f"{service.BACKEND} did not help: {exc}.")
        return {}, None
    more.append(service.attempt("ok", client, env.elapsed_ms(started)))
    chat = service.chat(data, channel)
    if chat is not None and chat.get("noforwards"):
        notes.append(f"{service.BACKEND} was not used: the owner of this channel forbids copying its posts.")
    elif chat is not None and chat.get("broadcast"):
        for message in service.own_messages(data, chat):
            if message["id"] in numbers and message.get("_") == "message" and not message.get("noforwards"):
                text, whole = service.rich_text(message.get("rich_message"))
                if text:
                    found[message["id"]] = (text, whole)
    return found, top - limit + 1


def _fill(items, hidden, found, reach, channel, notes) -> bool:
    """Put the service's texts in place of hidden posts and say so; True when something stays unread or incomplete."""
    taken, part, unread = [], [], []
    for place, post in hidden:
        if post.id not in found:
            unread.append(post.id)
            continue
        text, whole = found[post.id]
        items[place] = _item(post, channel, [service.FROM if whole else service.FROM_PART, text])
        items[place]["raw"]["text_from"] = service.BACKEND
        taken.append(str(post.id))
        if not whole:
            part.append(str(post.id))
    if taken:
        notes.append(f"The text of {len(taken)} post(s) ({', '.join(taken)}) comes from {service.BACKEND}, a "
                     "third-party service, because Telegram's web preview does not show them; it may lag behind or "
                     "differ from Telegram." + (f" Not complete there either: {', '.join(part)}." if part else ""))
    if unread:
        far = [str(n) for n in unread if reach is not None and n < reach]
        notes.append(f"{len(unread)} of {len(items)} posts were not read: Telegram's web preview does not show them "
                     f"({', '.join(map(str, unread))}). Read one by its link to get the start of its text." + (
                         f" {', '.join(far)}: beyond the {service.MAX_LIMIT} post numbers one request to "
                         f"{service.BACKEND} covers." if far else ""))
    return bool(unread or part)


def _check_limit(action, limit):
    if limit is not None and not 1 <= limit <= MAX_LIMIT:
        return env.usage(CHANNEL, action, f"--limit must be between 1 and {MAX_LIMIT}, got {limit}")
    return None


def run_read(args, ctx) -> dict:
    refusal = _refusal(args.target)
    if refusal:
        return env.usage(CHANNEL, "read", refusal)
    base, comment = split_comment(args.target)
    target = parse_target(args.target if comment is None else base)
    if target is not None and comment is not None:
        return env.usage(CHANNEL, "read", "this is a link to a comment: `read.py telegram comments <link>` reads the "
                         "comments around it; for the post itself drop `?comment=...`")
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
    more = []
    try:
        if post_id is not None:
            post = _embedded(client, channel, post_id)
        else:
            items, hidden, error, capped = _list(client, channel, args.limit or DEFAULT_LIMIT, args.before, None, notes)
            found, reach = _from_service(ctx, args, channel, [p for _, p in hidden], notes, more)
            unread = _fill(items, hidden, found, reach, channel, notes)
            notes.append("Posts are newest first.")
            return _envelope("read", input_, items, client, started, notes, error,
                             "post_text" if unread else "page_cap" if capped else None, more)
    except http.NotFound as exc:
        if post_id is None and not args.groups:
            return _envelope("read", input_, [], client, started, notes, env.error(exc.code, str(exc) + GROUPS_OFF))
        if post_id is None:
            return _group(ctx, client, args, channel, input_, started)
        return _envelope("read", input_, [], client, started, notes, env.error(exc.code, str(exc)))
    except http.HttpError as exc:
        return _envelope("read", input_, [], client, started, notes, env.error(exc.code, str(exc)))
    if post.person is not None:  # a message of a group: its page has the person who wrote it
        notes[0] = "Read from the message's public page on t.me."
    if not post.hidden:
        return _envelope("read", input_, [_item(post, channel)], client, started, notes)
    return _one_hidden(ctx, client, args, channel, post, input_, started, notes)


def _one_hidden(ctx, client, args, channel, post, input_, started, notes):
    """A post the preview does not show: its text from tg.i-c-a.su when the channel's web preview is open (so that
    neither a group nor a closed preview goes there), else the start of it from its link preview."""
    error, more, open_preview = None, [], True
    if args.service and not args.service_paused:
        try:
            open_preview = _fetch(client, f"{BASE}/s/{channel}").history
        except http.NotFound:
            open_preview = False
            notes.append(f"{service.BACKEND} was not asked: {channel} is not a channel with an open web preview.")
        except http.HttpError as exc:
            error, open_preview = env.error(exc.code, str(exc)), None
    found = _from_service(ctx, args, channel, [post], notes, more)[0] if open_preview else {}
    if post.id in found:
        text, whole = found[post.id]
        item = _item(post, channel, [service.FROM if whole else service.FROM_PART, text])
        item["raw"]["text_from"] = service.BACKEND
        notes.append(f"The text of this post comes from {service.BACKEND}, a third-party service: Telegram's web "
                     "preview does not show it. It may lag behind or differ from Telegram."
                     + ("" if whole else " The service has only part of it: do not present it as the whole post."))
        return _envelope("read", input_, [item], client, started, notes, error,
                         None if whole else "post_text", more)
    preview = None
    if error is None:
        try:
            preview = _link_preview(client, channel, post.id)
        except http.HttpError as exc:
            error = env.error(exc.code, str(exc))
    notes.append("Telegram's web preview does not show this post. The text comes from its link preview: it may "
                 "stop early, links and formatting are lost, hidden text is replaced with dots. Do not present "
                 "it as the whole post." if preview else
                 "Telegram's web preview does not show this post: it was not read.")
    return _envelope("read", input_, [_item(post, channel, [FROM_PREVIEW, preview] if preview else None)], client,
                     started, notes, error, "post_text", more)


def _group(ctx, client, args, channel, input_, started):
    """A name t.me has no preview for: read through tg.i-c-a.su only when its t.me page shows a group."""
    notes = ["Checked on the group's t.me page that the name is a public group."]
    try:
        profile = _fetch(client, f"{BASE}/{channel}")
        if not _MEMBERS.match((profile.extra or "").replace("\xa0", " ").strip()):
            raise http.NotFound(NO_GROUP)
    except http.HttpError as exc:
        return _envelope("read", input_, [], client, started, [], env.error(exc.code, str(exc)))
    attempts = [env.attempt(BACKEND, "ok", client.requests_made, env.elapsed_ms(started))]
    if service.bot_name(channel):
        return _envelope("read", input_, [], client, started, notes, env.error(
            "not_found", f"this public group cannot be read: {service.BOT_NAME}"))

    def answer(items=(), error=None, part=False):
        return env.envelope(CHANNEL, "read", input_, service.BACKEND, items, error=error,
                            meta={"attempts": attempts, "notes": notes, "truncated": "post_text" if part else None})

    if args.service_paused:
        return answer(error=env.error("rate_limited", f"{service.BACKEND}, which reads groups, is paused until "
                                      f"{args.service_paused} after it refused; tell the user and do not retry: the "
                                      "pause ends by itself"))
    if args.before == 1:
        notes.append("There is nothing below message 1.")
        return answer()
    svc, begun = service.client(ctx), time.monotonic()
    try:
        data = service.fetch(svc, channel, args.limit or DEFAULT_LIMIT, args.before - 1 if args.before else None)
        group = service.chat(data, channel)
        if group is None or group.get("broadcast") or not (group.get("megagroup") or group.get("gigagroup")):
            raise http.HttpError(f"{service.BACKEND} answered about another chat")
        if group.get("noforwards"):
            raise http.Blocked("the owner of this group forbids copying its messages, so it is not read")
    except http.HttpError as exc:
        attempts.append(service.attempt(exc.code, svc, env.elapsed_ms(begun), getattr(exc, "pause", None)))
        return answer(error=env.error(exc.code, str(exc)))
    attempts.append(service.attempt("ok", svc, env.elapsed_ms(begun)))
    notes.append(f"Read from {service.BACKEND}, a third-party service (Telegram has no web preview for groups): it "
                 "may lag behind or differ from Telegram.")
    items, other, protected, part, known = [], 0, 0, [], service.people(data)
    for message in sorted(service.own_messages(data, group), key=lambda m: m["id"], reverse=True):
        if args.before and message["id"] >= args.before:
            continue
        if message.get("_") != "message":
            other += 1
        elif message.get("noforwards"):
            protected += 1
        elif len(items) < (args.limit or DEFAULT_LIMIT):
            item, whole = service.message_item(message, group, channel, known)
            items.append(item)
            if not whole:
                part.append(str(message["id"]))
    left = [f"{other} service message(s) (joins, pins and the like)" if other else "",
            f"{protected} message(s) whose sender forbids copying" if protected else ""]
    if any(left):
        notes.append("Left out: " + "; ".join(x for x in left if x) + ".")
    if part:
        notes.append(f"Not complete at {service.BACKEND}: {', '.join(part)}; do not present them as whole.")
    notes.append("Messages are newest first.")
    return answer(items, part=bool(part))


def _discussion(client, channel, post_id, limit, comment, post_item, notes):
    """The comments, oldest first. Their number goes to the post's item, what the widget says about them to `notes`."""
    query = {"embed": 1, "discussion": 1, "comments_limit": limit}
    if comment is not None:  # a window of one leaves out the very comment it is around
        query.update(comments_limit=max(limit, 2), comment=comment)
    try:
        page = _fetch(client, f"{BASE}/{channel}/{post_id}?{urlencode(query)}")
    except http.NotFound as exc:  # the post is there: this is the widget's own failure, not a missing channel
        raise http.HttpError("Telegram's discussion widget did not open for this post") from exc
    post_item["engagement"]["comments"] = page.comments
    found = sorted((p for p in page.posts if p.is_comment and p.id is not None), key=lambda p: p.id)
    changed = "Telegram's page layout changed: {}; this plugin needs an update"
    if not found:
        said = (page.nothing or "").strip()
        if said == NO_COMMENTS:
            notes.append("No comments under this post.")
        elif said == NO_DISCUSSION:
            notes.append("Comments are turned off for this post or not open on the web.")
        else:
            raise http.HttpError(changed.format("no comments and no word about them"))
        return []
    if comment is None:
        found = found[-limit:]
    else:
        place = next((n for n, p in enumerate(found) if p.id == comment), None)
        if place is None:
            raise http.NotFound(f"no comment {comment} under {channel}/{post_id} (deleted, or under another post)")
        start = max(0, min(place - limit // 2, len(found) - limit))
        found = found[start:start + limit]
    total = f" of {page.comments}" if page.comments is not None else ""
    notes.append(f"Showing {len(found)}{total} comments, " + (
        "the latest ones" if comment is None else f"those around comment {comment}") + ", oldest first.")
    hidden = [str(p.id) for p in found if p.hidden]
    if hidden:
        notes.append(f"{len(hidden)} comment(s) were not read: Telegram opens them only in its app "
                     f"({', '.join(hidden)}).")
    comments = [_comment(p, channel, post_id) for p in found]
    # One or two comments without text can be media of a kind this plugin does not know; more of them cannot.
    if all(p.person is None for p in found) or (len(found) > 2 and not any(c["text"] for c in comments)):
        raise http.HttpError(changed.format("comments without a place for the author or without text"))
    nameless = sum(not c["author"] for c in comments)
    if nameless:
        notes.append(f"Telegram left out the names of the authors of {nameless} of these comments; it does so at times, "
                     "a later read may have them.")
    return comments


def run_comments(args, ctx) -> dict:
    refusal = _refusal(args.target)
    if refusal:
        return env.usage(CHANNEL, "comments", refusal)
    base, comment = split_comment(args.target)
    target = parse_target(base)
    if target is None or target[1] is None:
        return env.usage(CHANNEL, "comments", f"comments are read under one post: give its link "
                         f"(t.me/channel/<post>), got {args.target.strip()!r}")
    if comment is not None and not re.fullmatch(r"[1-9][0-9]{0,18}", comment):
        return env.usage(CHANNEL, "comments", f"`comment` in the link must be a comment's number, got {comment!r}")
    if (bad := _check_limit("comments", args.limit)) is not None:
        return bad
    channel, post_id = target
    comment = int(comment) if comment is not None else None
    input_ = {"channel": channel, "post": post_id, "comment": comment, "limit": args.limit}
    client = http.Client(min_interval=PAGE_PAUSE, max_requests=2, transport=ctx.transport, sleep=ctx.sleep)
    notes = ["Read from the post's public page and Telegram's discussion widget on t.me."]
    attempts, items, hidden, error = [], [], False, None
    backend, started = BACKEND, time.monotonic()
    try:
        post = _embedded(client, channel, post_id)
        items.append(_item(post, channel))
        if post.hidden:
            hidden = True
            notes.append("Telegram's web preview does not show this post: it was not read. `telegram read` with its "
                         "link gives the start of its text.")
        attempts.append(env.attempt(BACKEND, "ok", client.requests_made, env.elapsed_ms(started)))
        backend, started = COMMENTS_BACKEND, time.monotonic()
        items += _discussion(client, channel, post_id, args.limit or DEFAULT_LIMIT, comment, items[0], notes)
        hidden = hidden or any(item["text"] and HIDDEN_COMMENT in item["text"] for item in items[1:])
    except http.HttpError as exc:
        error = env.error(exc.code, str(exc))
    attempts.append(env.attempt(backend, error["code"] if error else "ok", client.requests_made - len(attempts),
                                env.elapsed_ms(started)))
    return env.envelope(CHANNEL, "comments", input_, BACKEND, items, error=error, meta={
        "attempts": attempts, "notes": notes, "truncated": "post_text" if hidden else None})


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
        items, hidden, error, capped = _list(client, channel, args.limit or DEFAULT_LIMIT, None, words, notes)
    except http.HttpError as exc:
        return _envelope("search", input_, [], client, started, notes, env.error(exc.code, str(exc)))
    more = []
    found, reach = _from_service(ctx, args, channel, [p for _, p in hidden], notes, more)
    unread = _fill(items, hidden, found, reach, channel, notes)
    notes.append("Posts are newest first.")
    return _envelope("search", input_, items, client, started, notes, error,
                     "post_text" if unread else "page_cap" if capped else None, more)

