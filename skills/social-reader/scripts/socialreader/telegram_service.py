"""tg.i-c-a.su (TelegramRSS by @xtrime, MIT): the text of Telegram posts the web preview does not show, and the
messages of public groups, which have no web preview at all. A private service run by one person, used with his
consent on these terms: a fallback after t.me, one request per call, no media, no polling, a pause after a refusal.

`GET /json/<name>?limit=1..100&id=<n>` answers with Telegram's own objects as JSON: messages numbered `n` or lower,
newest first (a number that does not exist gives its neighbours), the chats and users they name, a message's text as
HTML in `message`, a rich message as blocks in `rich_message` (`part: true`: not all of it). Refusals: 429 with a
`Cache-Status` detail (`rate-limit`, `flood-wait`, `ban`) and `Retry-After`, or another 4xx; a wrong name is banned
from the first time, for 5 minutes, then an hour, a day, 7 and 30 days, forgotten 24 hours after a ban ends. The body
of a refusal lists the earlier failed addresses of the asking IP, so no part of it is ever passed on.
"""

import datetime as dt
import json
import re
from urllib.parse import urlencode

from rsrc import envelope as env
from rsrc import http
from rsrc.html_markdown import to_markdown

BACKEND = "tg.i-c-a.su"
BASE = "https://tg.i-c-a.su/json/"
MAX_LIMIT = 100
SHORT_PAUSE = 600            # a rate limit: what it asks, and at least 10 minutes
LADDER_PAUSE = 25 * 3600     # a ban or another refusal: past its end, until the next ban would start over at 5 minutes
LONGEST_PAUSE = 30 * 86400
FROM = "[text from tg.i-c-a.su: Telegram's web preview does not show this post]"
FROM_PART = "[text from tg.i-c-a.su, not complete: Telegram's web preview does not show this post]"
_DETAIL = re.compile(r"detail=([a-z-]{1,20})")
_TG_LINK = re.compile(r"""<a\b[^>]*\bhref\s*=\s*["']?\s*tg:[^>]*>(.*?)</a\s*>""", re.IGNORECASE | re.DOTALL)


BOT_NAME = ("tg.i-c-a.su takes a name ending in \"bot\" for a bot, refuses it and counts that toward a ban of the "
            "asking address, so such names are not sent to it")


def bot_name(name: str) -> bool:
    """A name the service refuses as a bot's (its rule `/bot$/i`), whatever t.me says it is."""
    return name.lower().endswith("bot")


class Refused(http.HttpError):
    """The service said no: `pause` seconds before it may be asked again."""

    def __init__(self, code, message, pause):
        super().__init__(message)
        self.code, self.pause = code, pause


def client(ctx, requests=1):
    return http.Client(min_interval=0, max_requests=requests, transport=ctx.transport, sleep=ctx.sleep)


def _header(headers, name):
    for key, value in (headers.items() if hasattr(headers, "items") else ()):
        if key.lower() == name.lower():
            return value
    return None


def fetch(client, name, limit, upto=None) -> dict:
    """The service's answer for `name`: messages numbered `upto` or lower (the latest without it)."""
    params = {"limit": limit, **({"id": upto} if upto else {})}
    status, headers, body = client.request_with_headers("GET", f"{BASE}{name}?{urlencode(params)}",
                                                        {"Accept": "application/json"})
    if status == 200:
        try:
            data = json.loads(body)
        except ValueError:
            raise http.HttpError(f"{BACKEND} answered with something other than JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            raise http.HttpError(f"{BACKEND} answered without a list of messages")
        return data
    if not 400 <= status < 500:
        raise http.HttpError(f"{BACKEND} returned HTTP {status}")
    detail = _DETAIL.search(_header(headers, "Cache-Status") or "")
    detail = detail[1] if detail else None
    wait = (_header(headers, "Retry-After") or "").strip()
    wait = (min(int(wait), LONGEST_PAUSE) if len(wait) < 12 else LONGEST_PAUSE) if wait.isascii() and wait.isdecimal() else None
    said = f"{BACKEND} refused (HTTP {status}" + (f", {detail}" if detail else "") + (
        f", retry after {wait} s" if wait is not None else "") + ")"
    if status == 429 and detail in ("rate-limit", "flood-wait"):
        raise Refused("rate_limited", said, max(wait or 0, SHORT_PAUSE))
    raise Refused("rate_limited" if status == 429 else "blocked", said, (wait or 0) + LADDER_PAUSE)


def attempt(outcome, client, ms, pause=None) -> dict:
    found = {"backend": BACKEND, "outcome": outcome, "requests": client.requests_made, "ms": ms}
    if pause:
        found["pause_seconds"] = pause
    return found


def _names(entry) -> set:
    names = {entry.get("username")} | {u.get("username") for u in entry.get("usernames") or []
                                        if isinstance(u, dict) and u.get("active")}
    return {n.lower() for n in names if isinstance(n, str)}


def _username(entry):
    if isinstance(entry.get("username"), str):
        return entry["username"]
    return next((u["username"] for u in entry.get("usernames") or []
                 if isinstance(u, dict) and u.get("active") and isinstance(u.get("username"), str)), None)


def chat(data, name):
    """The chat of this name in the answer, or None."""
    return next((c for c in data.get("chats") or [] if isinstance(c, dict) and name in _names(c)), None)


def own_messages(data, found) -> list:
    """The answer's messages that belong to the chat `found`."""
    return [m for m in data["messages"] if isinstance(m, dict) and m.get("peer_id") == found.get("id")
            and isinstance(m.get("id"), int)]


# --- text ---------------------------------------------------------------------------------------------------

_INLINE = {"textBold", "textItalic", "textUnderline", "textStrike", "textFixed", "textSubscript", "textSuperscript",
           "textMarked", "textSpoiler", "textAnchor", "textAutoUrl", "textBotCommand", "textEmail", "textPhone",
           "textMention", "textHashtag", "textCashtag", "textAutoEmail", "textAutoPhone", "textBankCard"}
_PLAIN_BLOCKS = {"pageBlockParagraph", "pageBlockTitle", "pageBlockSubtitle", "pageBlockHeader", "pageBlockSubheader",
                 "pageBlockKicker", "pageBlockFooter", "pageBlockPreformatted", "pageBlockHeading1", "pageBlockHeading2",
                 "pageBlockHeading3", "pageBlockHeading4", "pageBlockHeading5", "pageBlockHeading6"}
_MARKS = {"pageBlockVideo": "[video]", "pageBlockAudio": "[audio]", "pageBlockMap": "[map]",
          "pageBlockEmbed": "[embedded content]", "pageBlockEmbedPost": "[embedded post]"}
_SILENT = {"pageBlockDivider", "pageBlockAnchor", "pageBlockAuthorDate", "pageBlockChannel", "pageBlockRelatedArticles"}


class _Rich:
    """A rich message as plain text; `complete` turns False at anything it does not know or cannot show."""

    def __init__(self, rich):
        self.complete = rich.get("part") is not True
        self.files = {d.get("id"): _file_name(d) for d in rich.get("documents") or [] if isinstance(d, dict)}

    def inline(self, node) -> str:
        if not isinstance(node, dict):
            return node if isinstance(node, str) else ""
        kind = node.get("_")
        if kind == "textEmpty":
            return ""
        if kind == "textPlain":
            return node.get("text") if isinstance(node.get("text"), str) else ""
        if kind == "textConcat":
            return "".join(self.inline(n) for n in node.get("texts") or [])
        if kind == "textUrl":
            return link(self.inline(node.get("text")), node.get("url"))
        if kind == "textCustomEmoji":
            return node.get("alt") if isinstance(node.get("alt"), str) else ""
        if kind == "textMath":
            return node.get("source") if isinstance(node.get("source"), str) else ""
        if kind == "textImage":
            return ""
        if kind not in _INLINE:
            self.complete = False
        return self.inline(node.get("text"))

    def caption(self, node) -> str:
        if not isinstance(node, dict):
            return ""
        words, credit = self.inline(node.get("text")).strip(), self.inline(node.get("credit")).strip()
        return f"{words} — {credit}" if words and credit else words or credit

    def blocks(self, blocks) -> str:
        return "\n\n".join(b for b in (self.block(n) for n in blocks or []) if b)

    def block(self, node) -> str:
        if not isinstance(node, dict):
            return ""
        kind = node.get("_")
        if kind in _PLAIN_BLOCKS:
            return _tidy(self.inline(node.get("text")))
        if kind in ("pageBlockBlockquote", "pageBlockPullquote"):
            said, by = _tidy(self.inline(node.get("text"))), _tidy(self.inline(node.get("caption")))
            return _quote(said + (f"\n— {by}" if by else ""))
        if kind == "pageBlockBlockquoteBlocks":
            by = _tidy(self.inline(node.get("caption")))
            return _quote(self.blocks(node.get("blocks")) + (f"\n— {by}" if by else ""))
        if kind in ("pageBlockList", "pageBlockOrderedList"):
            return "\n".join(self.item(i) for i in node.get("items") or [])
        if kind == "pageBlockDetails":
            return "\n".join(t for t in (_tidy(self.inline(node.get("title"))), self.blocks(node.get("blocks"))) if t)
        if kind == "pageBlockPhoto":
            return _with("[photo]", self.caption(node.get("caption")))
        if kind == "pageBlockDocument":
            name = self.files.get(node.get("document_id"))
            return _with(f"[file: {name}]" if name else "[file]", self.caption(node.get("caption")))
        if kind in ("pageBlockCollage", "pageBlockSlideshow"):
            marks = " ".join(self.block(i) for i in node.get("items") or [])
            return _with(marks, self.caption(node.get("caption")))
        if kind == "pageBlockCover":
            return self.block(node.get("cover"))
        if kind in _MARKS:
            return _with(_MARKS[kind], self.caption(node.get("caption")))
        if kind in _SILENT:
            return ""
        self.complete = False  # a table, a block the service could not show, or one this plugin does not know
        if kind == "pageBlockTable":
            return "[table]"
        return _tidy(self.inline(node.get("text"))) or self.blocks(node.get("blocks"))

    def item(self, node) -> str:
        if not isinstance(node, dict):
            return ""
        num = node.get("num")
        mark = (f"{num}." if not str(num).endswith(".") else str(num)) if num not in (None, "") else "-"
        if node.get("checkbox"):
            mark += " [x]" if node.get("checked") else " [ ]"
        if node.get("_") in ("pageListItemBlocks", "pageListOrderedItemBlocks"):
            body = "\n".join(b for b in map(self.block, node.get("blocks") or []) if b)
        else:
            if node.get("_") not in ("pageListItemText", "pageListOrderedItemText"):
                self.complete = False
            body = _tidy(self.inline(node.get("text")))
        pad = " " * (len(mark) + 1)
        return f"{mark} " + body.replace("\n", "\n" + pad)


def _tidy(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\xa0", " ").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in text.split("\n")) if text else ""


def _with(mark: str, caption: str) -> str:
    return f"{mark} {caption}" if caption else mark


def link(words: str, url) -> str:
    """A link as its words and full address; a tg: link (which can carry a person's id) as its words only."""
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        return words
    shown = words.strip()
    return url if shown in ("", url, url.split("://", 1)[1]) else f"{words} ({url})"


def rich_text(rich) -> tuple[str, bool]:
    """(text, whether it is all of the post) from a `rich_message`."""
    if not isinstance(rich, dict):
        return "", False
    reader = _Rich(rich)
    return reader.blocks(rich.get("blocks")), reader.complete


def html_text(html) -> str:
    """A message's HTML as Markdown, with tg: links (a person's numeric id) cut to their words before it is converted."""
    return to_markdown(_TG_LINK.sub(r"\1", html)).strip() if isinstance(html, str) else ""


def _file_name(document):
    for attribute in document.get("attributes") or []:
        if isinstance(attribute, dict) and attribute.get("_") == "documentAttributeFilename":
            return attribute.get("file_name") if isinstance(attribute.get("file_name"), str) else None
    return None


def _words(value) -> str:
    """A poll's text: a string, or `{"text": ...}` in newer layers."""
    if isinstance(value, dict):
        value = value.get("text")
    return value if isinstance(value, str) else ""


def media(media) -> list:
    """What a message carries besides its text, named: nothing is downloaded."""
    if not isinstance(media, dict):
        return []
    kind = media.get("_")
    if kind == "messageMediaPhoto":
        return ["[photo]"]
    if kind == "messageMediaDocument":
        document = media.get("document") if isinstance(media.get("document"), dict) else {}
        kinds = {a.get("_") for a in document.get("attributes") or [] if isinstance(a, dict)}
        if "documentAttributeSticker" in kinds:
            return ["[sticker]"]
        if media.get("round"):
            return ["[video message]"]
        if media.get("voice"):
            return ["[voice message]"]
        if media.get("video") or "documentAttributeVideo" in kinds:
            return ["[video]"]
        if "documentAttributeAudio" in kinds:
            return ["[audio]"]
        name = _file_name(document)
        return [f"[file: {name}]" if name else "[file]"]
    if kind == "messageMediaWebPage":
        page = media.get("webpage") if isinstance(media.get("webpage"), dict) else {}
        url = page.get("url")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            return []
        title = page.get("title") or page.get("site_name")
        title = title.strip() if isinstance(title, str) else ""
        return [f"[link card] {title}: {url}" if title else f"[link card] {url}"]
    if kind == "messageMediaPoll":
        poll = media.get("poll") if isinstance(media.get("poll"), dict) else {}
        lines = [f"Poll: {_words(poll.get('question')).strip()}"]
        lines += [f"- {_words(a.get('text')).strip()}" for a in poll.get("answers") or [] if isinstance(a, dict)]
        return ["\n".join(lines)]
    if kind in ("messageMediaGeo", "messageMediaGeoLive", "messageMediaVenue"):
        return ["[location]"]
    if kind == "messageMediaContact":
        return ["[contact]"]
    if kind == "messageMediaDice":
        return ["[dice]"]
    return ["[media]"]


def iso(stamp):
    if not isinstance(stamp, int) or isinstance(stamp, bool) or not 0 < stamp < 4102444800:
        return None
    return dt.datetime.fromtimestamp(stamp, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- a group's messages ---------------------------------------------------------------------------------------

def _by_id(entries) -> dict:
    return {e["id"]: e for e in entries or [] if isinstance(e, dict) and isinstance(e.get("id"), int)}


def _who(entry) -> tuple:
    """(name, username) of a user or a chat: a person's first name only, never a last name, id, phone or status."""
    if not isinstance(entry, dict):
        return None, None
    if entry.get("_") == "user":
        if entry.get("deleted"):
            return None, None
        name = entry.get("first_name")
    else:
        name = entry.get("title")
    name = name.strip() if isinstance(name, str) and name.strip() else None
    return name, _username(entry)


def people(data) -> tuple[dict, dict]:
    """The answer's users and chats by id, for `message_item`."""
    return _by_id(data.get("users")), _by_id(data.get("chats"))


def message_item(message, group, name, known) -> tuple[dict, bool]:
    """One message of a public group as an item, and whether its text is all of it. `known`: `people(data)`."""
    users, chats = known
    sender = message.get("from_id")
    who = group if sender is None else users.get(sender) or chats.get(sender) if isinstance(sender, int) else None
    author, username = _who(who)
    raw = {"kind": "message", "channel": name, "channel_title": _who(group)[0], "reply_to_id": None}
    parts = []
    forwarded = message.get("fwd_from")
    if isinstance(forwarded, dict):
        source = forwarded.get("from_id")
        # by the names the plugin may give; `from_name` (a hidden sender's display name) is not one of them
        source = _who(chats.get(source) or users.get(source))[0] if isinstance(source, int) else None
        parts.append(f"[forwarded from {source}]" if source else "[forwarded]")
        raw["forwarded"] = True
    marks = media(message.get("media"))
    parts += marks
    body, whole = "", True
    if isinstance(message.get("rich_message"), dict):
        body, whole = rich_text(message["rich_message"])
    if not body:
        body = html_text(message.get("message"))
    if body:
        parts.append(body)
    reply = message.get("reply_to")
    if isinstance(reply, dict) and reply.get("_") == "messageReplyHeader" and not reply.get("reply_to_peer_id"):
        to = reply.get("reply_to_msg_id")
        if isinstance(to, int) and not (reply.get("forum_topic") and not reply.get("reply_to_top_id")):
            raw["reply_to_id"] = str(to)  # in a topic without a reply, the number is the topic's, not a message's
    if username:
        raw["author_username"] = username
    if marks:
        raw["media"] = [m.split("\n", 1)[0] for m in marks]
    views = message.get("views")
    return env.item(id=f"{name}/{message['id']}", url=f"https://t.me/{name}/{message['id']}", title=None, author=author,
                    published_at=iso(message.get("date")), text="\n\n".join(parts) or None, source="telegram",
                    engagement={"views": views if isinstance(views, int) and not isinstance(views, bool) else None},
                    raw=raw), whole or not body
