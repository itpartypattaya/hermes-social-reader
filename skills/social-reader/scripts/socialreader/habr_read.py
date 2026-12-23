"""`habr read` and `habr list`: Habr articles with their comments, and Habr's RSS feeds. No account, no key.

`read` opens the article's public page, the one a browser shows: `/<lang>/[companies/<c>/]articles/<id>/comments/`
(the article page alone with `--limit 0`). Habr writes the page's data into it as a script's JSON
(`<script>window.__PINIA_STATE__=…`): the article and every comment with its place in the tree. That data is read
here; the page's markup is not. Habr's own API is for its internal needs (habr.com/ru/docs/help/api/), so it is not
used.

Habr moves an article between `/articles/<id>/` and a company blog's `/companies/<c>/articles/<id>/`. That one move
is followed, on habr.com and to the same article, after PAUSE seconds: habr.com's robots.txt asks 10 s between
requests (Crawl-delay). Any other move is an error. `list` reads one RSS feed in one request.
"""

import html
import json
import re
import time
import xml.etree.ElementTree as ElementTree
import xml.parsers.expat
from datetime import timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit

from rsrc import envelope as env
from rsrc import http

CHANNEL = "habr"
BACKEND = "habr-pages"
BASE = "https://habr.com"
PAUSE = 10.0  # seconds between requests of one call (robots.txt, Crawl-delay)
MAX_LIMIT, DEFAULT_LIMIT = 100, 20
MAX_REPLIES, DEFAULT_REPLIES = 10, 3
TEASER_CHARS = 300
TEXT_CAP = 400_000  # characters of one text gathered at most (the gate cuts an article at 60 000 anyway)
QUOTE_DEPTH = 4     # quote marks shown at most, however deep the quotes go

_ALIAS = r"[A-Za-z0-9_-]{1,64}"
_NUMBER = r"[0-9]{1,10}"
_HOST = r"(?:https?://)?(?:www\.|m\.)?habr\.com"
# Today's links (articles, news, posts, a company blog's articles), older ones (post, company/<c>/blog) and the short p.
_ARTICLE = re.compile(
    rf"^{_HOST}/(?:(ru|en)/)?(?:(?:companies/({_ALIAS})/)?(articles|news|posts|post|p)|company/{_ALIAS}/(blog))"
    rf"/({_NUMBER})(?:/(?:comments/?)?)?(?:[?#].*)?$", re.IGNORECASE | re.ASCII)
_ID = re.compile(_NUMBER, re.ASCII)
_FEED_LINK = re.compile(rf"^{_HOST}/(?:(ru|en)/)?(hubs|companies|users)/({_ALIAS})(?:/[^?#]*)?(?:[?#].*)?$",
                        re.IGNORECASE | re.ASCII)
_FEED_NAME = re.compile(rf"^(hub|company|user):({_ALIAS})$", re.ASCII)
_HABR_SITE = re.compile(r"^(?:https?://)?(?!(?:www|m)\.)[a-z0-9-]+\.habr\.com(?:[/?#:]|$)", re.IGNORECASE | re.ASCII)
_MOVE = re.compile(rf"https://habr\.com/(ru|en)/(?:companies/({_ALIAS})/)?articles/({_NUMBER})/(comments/)?", re.ASCII)
_PAGE_LINK = re.compile(rf"https://habr\.com/(?:ru|en)/(?:companies/{_ALIAS}/)?articles/({_NUMBER})/", re.ASCII)
_STATE = re.compile(r"<script(?:\s[^>]*)?>\s*window\.__PINIA_STATE__\s*=\s*", re.IGNORECASE | re.ASCII)
_OWN_PAGE = re.compile(r"<script(?:\s[^>]*)?>\s*window\.__(?:LOCALE|PINIA_STATE)__\s*=", re.IGNORECASE | re.ASCII)
_HTML = re.compile(rb"^\s*(?:<!doctype\s+html|<html)", re.IGNORECASE)
_SPACES = re.compile(r"[ \t\r\f\v\xa0]+")

LAYOUT = "Habr changed its page data: the article is not where this plugin looks for it; this plugin needs an update"
NOT_HABR = "Habr answered with a page that is not its own (likely an anti-bot check)"
OTHER_SITE = "only articles on habr.com are read (not Q&A, Career, Freelance or other Habr sites)"
FEEDS = {"hub": "hubs/{}/articles", "company": "companies/{}/articles", "user": "users/{}/publications/articles",
         "hubs": "hubs/{}/articles", "companies": "companies/{}/articles", "users": "users/{}/publications/articles"}


class _Mismatch(http.HttpError):
    code = "url_mismatch"


def register(subparsers, read=None, list_run=None) -> None:
    parser = subparsers.add_parser("habr", help="Habr articles with comments, and Habr's feeds")
    actions = parser.add_subparsers(dest="habr_action", metavar="ACTION", required=True)
    p = actions.add_parser("read", help="one article with its comments")
    p.add_argument("target", help="an article's link or its number")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                   help=f"comment threads, 0-{MAX_LIMIT} (default {DEFAULT_LIMIT}; 0: the article only)")
    p.add_argument("--replies", type=int, default=DEFAULT_REPLIES,
                   help=f"replies under each thread, 0-{MAX_REPLIES} (default {DEFAULT_REPLIES})")
    p.add_argument("--sort", choices=("top", "new"), default="top", help="threads by rating or newest first")
    p.set_defaults(run=read or run_read, action="read")
    p = actions.add_parser("list", help="a feed: all, hub:<alias>, company:<alias>, user:<alias>")
    p.add_argument("target", help="all, hub:<alias>, company:<alias>, user:<alias> or such a page's link")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"articles, 1-{MAX_LIMIT} (default {DEFAULT_LIMIT})")
    p.add_argument("--lang", choices=("ru", "en"), help="the feed's language (default: the link's, else ru)")
    p.set_defaults(run=list_run or run_list, action="list")


# --- input --------------------------------------------------------------------------------------------------

def parse_article(value: str) -> tuple[str, str | None, int] | None:
    """(language, company alias or None, article id) from a link or a bare id. News, posts and old links name the
    same article under /articles/, where Habr itself sends them; their company is then left to Habr's move."""
    value = value.strip()
    if _ID.fullmatch(value):
        return ("ru", None, int(value)) if int(value) else None
    match = _ARTICLE.match(value)
    if not match:
        return None
    lang, company, kind, _blog, number = match.groups()
    if not int(number):
        return None
    return (lang or "ru").lower(), company if (kind or "").lower() == "articles" else None, int(number)


def parse_feed(value: str) -> tuple[str | None, str] | None:
    """(language from the link or None, the feed's path under /<lang>/rss/)."""
    value = value.strip()
    if value == "all":
        return None, "articles"
    named = _FEED_NAME.match(value)
    if named:
        return None, FEEDS[named.group(1)].format(named.group(2))
    link = _FEED_LINK.match(value)
    if link:
        lang, kind, alias = link.groups()
        return (lang.lower() if lang else None), FEEDS[kind.lower()].format(alias)
    return None


# --- the article page ---------------------------------------------------------------------------------------

def _article_url(lang, company, number) -> str:
    return f"{BASE}/{lang}/" + (f"companies/{company}/" if company else "") + f"articles/{number}/"


def _move(location, number, comments) -> str | None:
    """The address of a move to the same article (into or out of a company blog) on habr.com, or None."""
    target = urljoin(BASE + "/", location)
    match = _MOVE.fullmatch(target)
    if not match or int(match.group(3)) != number or bool(match.group(4)) != comments:
        return None
    return target


def _status(status, headers, body, what):
    if status == 404:
        raise http.NotFound(f"Habr has no {what} here (it may not exist, be removed or be a draft)")
    if status == 451:
        raise http.NotFound(f"this {what} is closed in your region by Habr (HTTP 451)")
    if status == 429:
        wait = headers.get("Retry-After") if hasattr(headers, "get") else None
        after = f" (retry after {wait} s)" if isinstance(wait, str) and wait.isdecimal() else ""
        raise http.RateLimited(f"Habr rate limit (HTTP 429){after}; stopped without retrying")
    if status in (401, 403):
        if what == "article" and _OWN_PAGE.search(body.decode("utf-8", "replace")):
            raise http.NotFound(f"this article is closed or hidden on Habr (HTTP {status})")
        raise http.Blocked(f"Habr refused access (HTTP {status})")
    if status != 200:
        raise http.HttpError(f"Habr returned HTTP {status}")


def _location(headers) -> str:
    value = headers.get("Location") if hasattr(headers, "get") else None
    return value if isinstance(value, str) else ""


def _state(body: bytes) -> dict:
    """The page's data from its own script; a page without it is either Habr's (its layout changed) or not."""
    text = body.decode("utf-8", "replace")
    for match in _STATE.finditer(text):
        try:
            state, _ = json.JSONDecoder().raw_decode(text, match.end())
        except ValueError:
            continue
        if isinstance(state, dict):
            return state
    if _OWN_PAGE.search(text):
        raise http.HttpError(LAYOUT)
    raise http.Blocked(NOT_HABR)


def _page(client, lang, company, number, comments) -> tuple[dict, str]:
    """The page's data and the article's address, following one move to the same article."""
    url = _article_url(lang, company, number) + ("comments/" if comments else "")
    for hop in range(2):
        status, headers, body = client.request_with_headers("GET", url, {"Accept": "text/html"})
        if 300 <= status < 400:
            moved = _move(_location(headers), number, comments) if hop == 0 else None
            if moved is None:
                raise http.HttpError(f"Habr moved the page to {_location(headers) or 'an unnamed address'}, which "
                                     "this plugin does not follow")
            url = moved
            continue
        _status(status, headers, body, "article")
        return _state(body), url.removesuffix("comments/")
    raise http.HttpError(LAYOUT)  # not reached: the second move raises above


def _find(state, path):
    for key in path:
        state = state.get(key) if isinstance(state, dict) else None
    return state


def _article(state, number) -> dict:
    articles = _find(state, ("articlesList", "articlesList"))
    if not isinstance(articles, dict):
        raise http.HttpError(LAYOUT)
    article = articles.get(str(number))
    if article is None:
        if articles:
            raise _Mismatch(f"Habr's page holds another article than {number}")
        raise http.HttpError(LAYOUT)
    if not isinstance(article, dict) or not isinstance(article.get("textHtml"), str) \
            or not isinstance(article.get("titleHtml"), str):
        raise http.HttpError(LAYOUT)
    if article.get("id") is not None and str(article["id"]) != str(number):
        raise _Mismatch(f"Habr's page holds article {article['id']}, not {number}")
    return article


# --- HTML to plain text -------------------------------------------------------------------------------------

_BLOCKS = {"p", "div", "figure", "figcaption", "table", "tbody", "thead", "ul", "ol", "pre", "blockquote", "hr",
           "h1", "h2", "h3", "h4", "h5", "h6", "details", "summary", "section", "dl", "dt", "dd", "li"}
_PARAGRAPHS = {"p", "figure", "table", "ul", "ol", "hr", "h1", "h2", "h3", "h4", "h5", "h6"}
_SKIP = {"script", "style", "template", "noscript"}


class _Line(str):
    """A line of a code block: kept as it is (blank, indented, with trailing spaces)."""


class _Text(HTMLParser):
    """Habr's article and comment HTML as plain text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines, self.line = [], []
        self.pre = self.skip = self.quote = self.items = 0
        self.links = []    # open links: [href, start index in self.line]
        self.cells = None  # the cells of an open table row
        self.cell = False  # inside a cell: everything stays on the row's line
        self.size, self.full = 0, False

    def _add(self, text):
        if self.full:
            return
        if self.size + len(text) > TEXT_CAP:
            text = text[:max(0, TEXT_CAP - self.size)]
            self.full = True
        self.size += len(text)
        self.line.append(text)

    def _break(self):
        text = "".join(self.line)
        self.line = []
        if self.pre:
            lines = text.split("\n")
            if lines and lines[-1] == "":
                lines.pop()  # the newline that ends the code
            self.lines.extend(_Line(line) for line in lines)
            self.size += len(lines)
            return
        text = _SPACES.sub(" ", text).strip()
        if text:
            self.lines.append("> " * min(self.quote, QUOTE_DEPTH) + text)
            self.size += 2 * min(self.quote, QUOTE_DEPTH) + 1

    def _blank(self):
        self._break()
        if self.lines and self.lines[-1] != "" and not self.full:
            self.lines.append("")
            self.size += 1

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag in _SKIP:
            self.skip += 1
        if self.skip:
            return
        if tag == "tr":
            self._break()
            self.cells = []
        elif tag in ("td", "th") and self.cells is not None:
            self.line, self.cell = [], True
        elif self.cell and (tag in _BLOCKS or tag == "br"):
            self.line.append(" / " if tag == "br" else " ")
        elif tag == "br":
            self._break()
        elif tag == "li":
            self._break()
            self.items += 1
            self.line.append("- ")
        elif self.items and tag in _BLOCKS and tag not in ("pre", "blockquote"):
            self.line.append(" ")
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._blank()
            self.line.append("#" * int(tag[1]) + " ")
        elif tag == "pre":
            self._blank()
            self.pre += 1
        elif tag == "blockquote":
            self._blank()
            self.quote += 1
        elif tag in _BLOCKS:
            self._blank() if tag in _PARAGRAPHS else self._break()
        elif tag == "a":
            self.links.append([a.get("href", ""), len(self.line)])
        elif tag == "img":
            alt = " ".join(a.get("alt", "").split())
            if "formula" in a.get("class", "").split():
                formula = alt or " ".join(a.get("source", "").split())
                self._add(f"[formula: {formula}]" if formula else "[formula]")
            else:
                self._add(f"[image: {alt}]" if alt else "[image]")
        elif tag in ("iframe", "video"):
            self._add("[video]")

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in ("td", "th") and self.cells is not None:
            self.cells.append(_SPACES.sub(" ", "".join(self.line).replace("\n", " ")).strip())
            self.line, self.cell = [], False
        elif tag == "tr" and self.cells is not None:
            self.line = [" | ".join(self.cells)]
            self.cells = None
            self._break()
        elif self.cell and tag in _BLOCKS:
            self.line.append(" ")
        elif tag == "li":
            self.items = max(0, self.items - 1)
            self._break()
        elif self.items and tag in _BLOCKS and tag not in ("pre", "blockquote"):
            self.line.append(" ")
        elif tag == "a" and self.links:
            href, start = self.links.pop()
            shown = "".join(self.line[start:])
            self.line[start:] = [_link(shown, href)]
        elif tag == "pre":
            self._break()
            self.pre = max(0, self.pre - 1)
            self._blank()
        elif tag == "blockquote":
            self._break()
            self.quote = max(0, self.quote - 1)
            self._blank()
        elif tag in _BLOCKS:
            self._break()
            if tag in _PARAGRAPHS:
                self._blank()

    def handle_data(self, data):
        if not self.skip:
            self._add(data if self.pre and not self.cell else data.replace("\n", " "))

    def text(self) -> str:
        self.close()
        self._break()
        out, blank = [], False
        for line in self.lines:
            if isinstance(line, _Line):
                if blank:
                    out.append("")
                out.append(str(line))
                blank = False
            elif line == "":
                blank = bool(out)
            else:
                if blank:
                    out.append("")
                out.append(line.rstrip())
                blank = False
        text = "\n".join(out).strip("\n")
        if self.full:
            text += f"\n[text stopped at {TEXT_CAP} characters: the rest was not read]"
        return text


def _link(shown: str, href: str) -> str:
    """A link as "words (address)" when the address is a web address with a host; else the words only."""
    core = " ".join(shown.split())
    href = href.strip()
    try:
        parts = urlsplit(href)
        host = parts.hostname
    except ValueError:
        return shown
    if parts.scheme.lower() not in ("http", "https") or not host or any(c.isspace() for c in href):
        return shown  # an anchor on the page, a relative, javascript: or data: address: the words only
    bare = href.split("://", 1)[1]
    if not core or core in (href, bare, bare.rstrip("/"), href.rstrip("/")):
        return href
    return f"{core} ({href})"


def plain(fragment) -> str:
    if not isinstance(fragment, str) or not fragment:
        return ""
    parser = _Text()
    parser.feed(fragment)
    return parser.text()


def _title(value) -> str | None:
    if not isinstance(value, str):
        return None
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", value)).split()) or None


def _iso(stamp):
    if not isinstance(stamp, str) or not stamp:
        return None
    return stamp.replace("+00:00", "Z")


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _alias(author):
    alias = author.get("alias") if isinstance(author, dict) else None
    return alias if isinstance(alias, str) and alias else None


def _hubs(article) -> list[dict]:
    return [h for h in article.get("hubs") or [] if isinstance(h, dict)]


def _company(article) -> str | None:
    alias = next((h.get("alias") for h in _hubs(article) if h.get("type") == "corporative"), None)
    return alias if isinstance(alias, str) and re.fullmatch(_ALIAS, alias) else None


def _article_item(article, url, notes) -> dict:
    stats = article.get("statistics") if isinstance(article.get("statistics"), dict) else {}
    hubs = _hubs(article)
    tags = [_title(t.get("titleHtml")) for t in article.get("tags") or [] if isinstance(t, dict)]
    if article.get("polls"):
        notes.append("The article has a poll; it is not shown.")
    if article.get("hasRegionalRestrictions"):
        notes.append("Habr closes this article in some regions.")
    enabled = article.get("commentsEnabled")
    if isinstance(enabled, dict) and enabled.get("status") is False:
        notes.append("Comments on this article are closed.")
    score = stats.get("score")
    return env.item(
        id=url.rstrip("/").rsplit("/", 1)[-1], url=url, title=_title(article["titleHtml"]),
        author=_alias(article.get("author")), published_at=_iso(article.get("timePublished")),
        text=plain(article["textHtml"]) or None, source=CHANNEL,
        engagement={"score": score if isinstance(score, int) and not isinstance(score, bool) else None,
                    "views": _count(stats.get("readingCount")), "bookmarks": _count(stats.get("favoritesCount")),
                    "comments": _count(stats.get("commentsCount"))},
        raw={"kind": "article", "post_type": article.get("postType"), "lang": article.get("lang"),
             "hubs": [h.get("alias") for h in hubs if h.get("alias")], "tags": [t for t in tags if t],
             "reading_time": _count(article.get("readingTime")), "company": _company(article)})


# --- comments -----------------------------------------------------------------------------------------------

def _key(value) -> str | None:
    """Habr's comment ids are strings; numbers are taken as the same ids."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    return value if isinstance(value, str) and value else None


def _score(ref):
    score = ref.get("score")
    return score if isinstance(score, (int, float)) and not isinstance(score, bool) else 0


def _tree(refs, root, sort) -> tuple[list[str], dict]:
    """(thread starters in reading order, comment id -> its replies in order). A comment's place is its parentId;
    the replies' order is the one its comment lists, then any reply it does not list. Starters: Habr's threads,
    sorted (stable, so equal ones keep Habr's order), then replies whose comment is missing from the page, then one
    comment of each loop no thread reaches."""
    parent = {c: (_key(r.get("parentId")) if _key(r.get("parentId")) in refs else None) for c, r in refs.items()}
    replies = {c: [] for c in refs}
    for c, ref in refs.items():
        listed = ref.get("children") if isinstance(ref.get("children"), list) else []
        for child in map(_key, listed):
            if child in refs and parent[child] == c and child not in replies[c]:
                replies[c].append(child)
    for c, p in parent.items():
        if p is not None and c not in replies[p]:
            replies[p].append(c)
    starts = [c for c in dict.fromkeys(map(_key, root)) if c in refs and parent[c] is None]
    if sort == "new":
        starts.sort(key=lambda c: str(refs[c].get("timePublished") or ""), reverse=True)
    else:
        starts.sort(key=lambda c: _score(refs[c]), reverse=True)
    listed = set(starts)
    starts += [c for c in refs if parent[c] is None and c not in listed]
    reached = set()
    for start in starts:
        stack = [start]
        while stack:
            c = stack.pop()
            if c not in reached:
                reached.add(c)
                stack += replies[c]
    for c in refs:  # loops: no comment of them has a missing parent
        if c not in reached:
            starts.append(c)
            stack = [c]
            while stack:
                d = stack.pop()
                if d not in reached:
                    reached.add(d)
                    stack += replies[d]
    return starts, replies


def _comments(refs, root, limit, replies_each, sort, url) -> tuple[list[dict], int, int]:
    """(comments in reading order, threads shown, threads in all)."""
    starts, replies = _tree(refs, root, sort)
    items, seen = [], set()
    for start in starts[:limit]:
        seen.add(start)
        items.append(_comment(start, refs[start], None, 1, url))
        stack, under = [(c, start, 2) for c in reversed(replies[start])], 0
        while stack and under < replies_each:
            cid, parent, depth = stack.pop()
            if cid in seen:
                continue
            seen.add(cid)
            under += 1
            items.append(_comment(cid, refs[cid], parent, depth, url))
            stack += [(c, cid, depth + 1) for c in reversed(replies[cid])]
    return items, min(limit, len(starts)), len(starts)


def _comment(cid, ref, parent, depth, url) -> dict:
    author = ref.get("author")
    deleted = ref.get("status") != "published" or not _alias(author)
    score = ref.get("score")
    return env.item(
        id=cid, url=f"{url}comments/#comment_{cid}", author=None if deleted else _alias(author),
        published_at=_iso(ref.get("timePublished")), text="[deleted]" if deleted else plain(ref.get("message")) or None,
        source=CHANNEL, engagement={"score": score if isinstance(score, int) and not isinstance(score, bool) else None},
        raw={"kind": "reply" if parent else "comment", "parent_id": parent, "depth": depth,
             "by_article_author": ref.get("isPostAuthor") is True})


# --- run ----------------------------------------------------------------------------------------------------

def _envelope(action, input_, items, client, started, notes, error=None, readable=None):
    meta = {"attempts": [env.attempt(BACKEND, error["code"] if error else "ok", client.requests_made,
                                     env.elapsed_ms(started))], "notes": notes}
    if readable is not None:
        meta["readable_comments"] = readable
    return env.envelope(CHANNEL, action, input_, BACKEND, items, error=error, meta=meta)


def run_read(args, ctx) -> dict:
    if _HABR_SITE.match(args.target.strip()):
        return env.usage(CHANNEL, "read", OTHER_SITE)
    target = parse_article(args.target)
    if target is None:
        return env.usage(CHANNEL, "read", "expected a habr.com article link (habr.com/ru/articles/<number>/) or the "
                         f"article's number, got {args.target.strip()!r}")
    if not 0 <= args.limit <= MAX_LIMIT:
        return env.usage(CHANNEL, "read", f"--limit must be between 0 and {MAX_LIMIT}, got {args.limit}")
    if not 0 <= args.replies <= MAX_REPLIES:
        return env.usage(CHANNEL, "read", f"--replies must be between 0 and {MAX_REPLIES}, got {args.replies}")
    lang, company, number = target
    input_ = {"id": str(number), "lang": lang, "limit": args.limit, "replies": args.replies, "sort": args.sort}
    started = time.monotonic()
    client = http.Client(min_interval=PAUSE, max_requests=2, transport=ctx.transport, sleep=ctx.sleep)
    notes = ["Read from the article's public page on habr.com."]
    comments = args.limit > 0
    try:
        state, url = _page(client, lang, company, number, comments)
        article = _article(state, number)
    except http.HttpError as exc:
        return _envelope("read", input_, [], client, started, notes, env.error(exc.code, str(exc)))
    if "/companies/" not in url and _company(article):  # Habr would move it there: name the blog's address
        url = _article_url(url.split("/")[3], _company(article), number)
    items = [_article_item(article, url, notes)]
    if not comments:
        notes.append("Comments were not read (--limit 0).")
        return _envelope("read", input_, items, client, started, notes)
    tree = _find(state, ("comments", "articleComments", str(number)))
    refs = tree.get("refs") if isinstance(tree, dict) else None
    root = tree.get("root") if isinstance(tree, dict) else None
    if not isinstance(refs, dict) or not isinstance(root, list):
        notes.append("The comments were not read: Habr's page had the article but not its comments.")
        return _envelope("read", input_, items, client, started, notes,
                         env.error("upstream_error", "Habr's page had no comment data for this article"))
    refs = {_key(c): r for c, r in refs.items() if _key(c) and isinstance(r, dict)}
    if not refs:
        notes.append("The article has no comments.")
        return _envelope("read", input_, items, client, started, notes, readable=0)
    shown, threads, total = _comments(refs, root, args.limit, args.replies, args.sort, url)
    items += shown
    order = "by rating" if args.sort == "top" else "newest first"
    notes.append(f"Showing {len(shown)} of {len(refs)} comments: {threads} of {total} threads ({order}), each with "
                 f"up to {args.replies} replies in the thread's order (raw.parent_id, raw.depth).")
    return _envelope("read", input_, items, client, started, notes, readable=len(refs))


# --- feeds --------------------------------------------------------------------------------------------------

class _Teaser(HTMLParser):
    """A feed item's teaser as plain text: no images, no "Read more" link (Habr's link to #habracut)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.cut = [], 0

    def handle_starttag(self, tag, attrs):
        if tag == "a" and "#habracut" in (dict(attrs).get("href") or ""):
            self.cut += 1
        elif tag in ("p", "br", "div", "li"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag == "a" and self.cut:
            self.cut -= 1

    def handle_data(self, data):
        if not self.cut:
            self.parts.append(data)


def _teaser(fragment) -> str | None:
    parser = _Teaser()
    parser.feed(fragment or "")
    parser.close()
    text = " ".join("".join(parser.parts).replace("\xa0", " ").split())
    if len(text) > TEASER_CHARS:
        text = text[:TEASER_CHARS - 1].rstrip() + "…"
    return text or None


def _date(value):
    try:
        stamp = parsedate_to_datetime(value or "")
    except (TypeError, ValueError, IndexError):
        return None
    if stamp is None or stamp.tzinfo is None:
        return None
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _feed_link(node) -> tuple[str, str] | None:
    """(article id, its link without query) from the item's guid, else its link; only habr.com articles."""
    for field in ("guid", "link"):
        value = (node.findtext(field) or "").strip().split("?", 1)[0].split("#", 1)[0]
        match = _PAGE_LINK.fullmatch(value)
        if match:
            return match.group(1), value
    return None


def _feed_item(node) -> dict | None:
    link = _feed_link(node)
    if link is None:
        return None
    creator = " ".join((node.findtext("{http://purl.org/dc/elements/1.1/}creator") or "").split())
    author, _, rest = creator.partition(" (")
    company = rest.rstrip(")").split(",", 1)[0].strip() if rest else None
    return env.item(id=link[0], url=link[1], title=_title(node.findtext("title")),
                    author=author or None, published_at=_date(node.findtext("pubDate")),
                    text=_teaser(node.findtext("description")), source=CHANNEL, engagement=None,
                    raw={"kind": "article", "company": company or None,
                         "categories": [" ".join(c.text.split()) for c in node.findall("category") if c.text]})


class _Declared(Exception):
    pass


def _refuse_declarations(body: bytes) -> None:
    """Raises when the XML declares a document type or entities, in whatever encoding it comes; text that only
    mentions them (inside CDATA, say) is text."""
    parser = xml.parsers.expat.ParserCreate()
    seen = {"doctype": False}

    def doctype(*_):
        seen["doctype"] = True

    def entity(*_):
        raise _Declared("Habr's feed declares entities, which this plugin does not read")

    def doctype_end():
        raise _Declared("Habr's feed declares a document type, which this plugin does not read")

    parser.StartDoctypeDeclHandler = doctype
    parser.EntityDeclHandler = entity
    parser.UnparsedEntityDeclHandler = entity
    parser.EndDoctypeDeclHandler = doctype_end
    try:
        parser.Parse(body, True)
    except xml.parsers.expat.ExpatError:
        if seen["doctype"]:
            raise _Declared("Habr's feed declares a document type, which this plugin does not read") from None
        return  # not XML at all: ElementTree says so below


def _feed(client, url) -> list:
    status, headers, body = client.request_with_headers("GET", url, {"Accept": "application/rss+xml, text/xml"})
    if 300 <= status < 400:
        raise http.HttpError(f"Habr moved the feed to {_location(headers) or 'an unnamed address'}, which this plugin "
                             "does not follow")
    _status(status, headers, body, "feed")
    if _HTML.match(body):
        raise http.Blocked("Habr answered with a web page instead of the feed (likely an anti-bot check)")
    try:
        _refuse_declarations(body)
    except _Declared as exc:
        raise http.HttpError(str(exc)) from None
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        raise http.HttpError("Habr's feed is not readable XML") from None
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise http.HttpError("Habr's answer is not an RSS feed")
    return channel.findall("item")


def run_list(args, ctx) -> dict:
    feed = parse_feed(args.target)
    if feed is None:
        return env.usage(CHANNEL, "list", "expected all, hub:<alias>, company:<alias>, user:<alias> or a habr.com "
                         f"hub, company or user link, got {args.target.strip()!r}")
    if not 1 <= args.limit <= MAX_LIMIT:
        return env.usage(CHANNEL, "list", f"--limit must be between 1 and {MAX_LIMIT}, got {args.limit}")
    link_lang, path = feed
    lang = args.lang or link_lang or "ru"
    input_ = {"feed": path, "lang": lang, "limit": args.limit}
    url = f"{BASE}/{lang}/rss/{path}/?" + urlencode({"fl": lang, "limit": args.limit})
    started = time.monotonic()
    client = http.Client(min_interval=PAUSE, max_requests=1, transport=ctx.transport, sleep=ctx.sleep)
    notes = ["Read from Habr's RSS feed; the text is the article's teaser."]
    try:
        nodes = _feed(client, url)
    except http.HttpError as exc:
        return _envelope("list", input_, [], client, started, notes, env.error(exc.code, str(exc)))
    read = [_feed_item(node) for node in nodes]
    items = [item for item in read if item is not None]
    left_out = len(read) - len(items)
    if read and not items:
        return _envelope("list", input_, [], client, started, notes, env.error(
            "upstream_error", f"Habr's feed held {left_out} entries, none with a habr.com article link"))
    if left_out:
        notes.append(f"Left out {left_out} entr{'y' if left_out == 1 else 'ies'} without a habr.com article link.")
    items = items[:args.limit]
    if items:
        notes.append("Articles are newest first; read one with `habr read <link>`.")
    return _envelope("list", input_, items, client, started, notes)
