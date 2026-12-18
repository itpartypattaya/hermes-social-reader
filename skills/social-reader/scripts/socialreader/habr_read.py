"""`habr read` and `habr list`: Habr articles with their comments, and Habr's RSS feeds. No account, no key.

`read` opens the article's public page, the one a browser shows: `/<lang>/[companies/<c>/]articles/<id>/comments/`
(the article page alone with `--limit 0`). Habr writes the page's data into it as a script's JSON
(`window.__PINIA_STATE__`): the article and every comment with its place in the tree. That data is read here; the
page's markup is not. Habr's own API is for its internal needs (habr.com/ru/docs/help/api/), so it is not used.

Habr moves an article of a company blog from `/articles/<id>/` to `/companies/<c>/articles/<id>/`. That one move
is followed, on habr.com and to the same article, after PAUSE seconds: habr.com's robots.txt asks 10 s between
requests (Crawl-delay). Any other move is an error. `list` reads one RSS feed in one request.
"""

import html
import json
import re
import time
import xml.etree.ElementTree as ElementTree
from datetime import timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin

from rsrc import envelope as env
from rsrc import http

CHANNEL = "habr"
BACKEND = "habr-pages"
BASE = "https://habr.com"
PAUSE = 10.0  # seconds between requests of one call (robots.txt, Crawl-delay)
MAX_LIMIT, DEFAULT_LIMIT = 100, 20
MAX_REPLIES, DEFAULT_REPLIES = 10, 3
TEASER_CHARS = 300
STATE = "window.__PINIA_STATE__="

_ALIAS = r"[A-Za-z0-9_-]{1,64}"
_HOST = r"(?:https?://)?(?:www\.)?habr\.com"
_ARTICLE = re.compile(rf"^{_HOST}/(?:(ru|en)/)?(?:companies/({_ALIAS})/)?(articles|news|posts)/(\d{{1,10}})"
                      r"(?:/(?:comments/?)?)?(?:[?#].*)?$", re.IGNORECASE)
_ID = re.compile(r"\d{1,10}")
_FEED_LINK = re.compile(rf"^{_HOST}/(?:(ru|en)/)?(hubs|companies|users)/({_ALIAS})(?:/[^?#]*)?(?:[?#].*)?$",
                        re.IGNORECASE)
_FEED_NAME = re.compile(rf"^(hub|company|user):({_ALIAS})$")
_HABR_SITE = re.compile(r"^(?:https?://)?(?!www\.)[a-z0-9-]+\.habr\.com(?:[/?#:]|$)", re.IGNORECASE)
_HTML = re.compile(rb"^\s*(?:<!doctype\s+html|<html)", re.IGNORECASE)
_SPACES = re.compile(r"[ \t\r\f\v\xa0]+")

LAYOUT = "Habr changed its page data: the article is not where this plugin looks for it; this plugin needs an update"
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
    """(language, company alias or None, article id) from a link or a bare id. News and posts links name the
    same article under /articles/, where Habr itself sends them; their company is then left to Habr's move."""
    value = value.strip()
    if _ID.fullmatch(value):
        return ("ru", None, int(value)) if int(value) else None
    match = _ARTICLE.match(value)
    if not match:
        return None
    lang, company, kind, number = match.groups()
    if not int(number):
        return None
    return (lang or "ru").lower(), company if kind.lower() == "articles" else None, int(number)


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


def _move(location, lang, number, comments) -> str | None:
    """The address of a move to the same article in a company blog on habr.com, or None."""
    target = urljoin(BASE + "/", location)
    match = re.fullmatch(rf"https://habr\.com/(ru|en)/companies/({_ALIAS})/articles/(\d{{1,10}})/" +
                         ("comments/" if comments else ""), target)
    if not match or int(match.group(3)) != number:
        return None
    return target


def _status(status, headers, what):
    if status == 404:
        raise http.NotFound(f"Habr has no {what} here (it may not exist, be removed or be a draft)")
    if status == 451:
        raise http.NotFound(f"this {what} is closed in your region by Habr (HTTP 451)")
    if status == 429:
        wait = headers.get("Retry-After") if hasattr(headers, "get") else None
        after = f" (retry after {wait} s)" if isinstance(wait, str) and wait.isdecimal() else ""
        raise http.RateLimited(f"Habr rate limit (HTTP 429){after}; stopped without retrying")
    if status in (401, 403):
        raise http.Blocked(f"Habr refused access (HTTP {status})")
    if status != 200:
        raise http.HttpError(f"Habr returned HTTP {status}")


def _location(headers) -> str:
    value = headers.get("Location") if hasattr(headers, "get") else None
    return value if isinstance(value, str) else ""


def _state(body: bytes) -> dict:
    text = body.decode("utf-8", "replace")
    start = text.find(STATE)
    if start < 0:
        raise http.HttpError(LAYOUT)
    try:
        state, _ = json.JSONDecoder().raw_decode(text, start + len(STATE))
    except ValueError:
        raise http.HttpError(LAYOUT) from None
    if not isinstance(state, dict):
        raise http.HttpError(LAYOUT)
    return state


def _page(client, lang, company, number, comments) -> tuple[dict, str]:
    """The page's data and the article's address, following one move to the company blog."""
    url = _article_url(lang, company, number) + ("comments/" if comments else "")
    for hop in range(2):
        status, headers, body = client.request_with_headers("GET", url, {"Accept": "text/html"})
        if 300 <= status < 400:
            moved = _move(_location(headers), lang, number, comments) if hop == 0 else None
            if moved is None:
                raise http.HttpError(f"Habr moved the page to {_location(headers) or 'an unnamed address'}, which "
                                     "this plugin does not follow")
            url = moved
            continue
        _status(status, headers, "article")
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
    if not isinstance(article, dict) or not isinstance(article.get("textHtml"), str) or not isinstance(article.get("titleHtml"), str):
        raise http.HttpError(LAYOUT)
    return article


# --- HTML to plain text -------------------------------------------------------------------------------------

_BLOCKS = {"p", "div", "figure", "figcaption", "table", "tbody", "thead", "ul", "ol", "pre", "blockquote", "hr",
           "h1", "h2", "h3", "h4", "h5", "h6", "details", "summary", "section", "dl", "dt", "dd"}
_SKIP = {"script", "style", "template", "noscript"}


class _Text(HTMLParser):
    """Habr's article and comment HTML as plain text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines, self.line = [], []
        self.pre = self.skip = 0
        self.quote = 0
        self.links = []   # open links: [href, start index in self.line]
        self.items = 0     # open list items: a paragraph inside one does not break the line
        self.cells = None  # the cells of an open table row

    def _break(self):
        text = "".join(self.line)
        if self.pre:
            self.lines.extend(text.split("\n"))
        else:
            text = _SPACES.sub(" ", text).strip()
            if text:
                self.lines.append("> " * self.quote + text)
        self.line = []

    def _blank(self):
        self._break()
        if self.lines and self.lines[-1] != "":
            self.lines.append("")

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag in _SKIP:
            self.skip += 1
        if self.skip:
            return
        if tag == "br":
            self._break()
        elif tag == "tr":
            self._break()
            self.cells = []
        elif tag in ("td", "th") and self.cells is not None:
            self.line = []
        elif tag == "li":
            self._break()
            self.items += 1
            self.line.append("- ")
        elif tag in _BLOCKS and (self.cells is not None or self.items) and tag not in ("table", "pre", "blockquote"):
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
            self._blank() if tag in ("p", "figure", "table", "ul", "ol", "hr") else self._break()
        elif tag == "a":
            self.links.append([a.get("href", ""), len(self.line)])
        elif tag == "img":
            alt = " ".join(a.get("alt", "").split())
            if "formula" in a.get("class", "").split():
                formula = alt or " ".join(a.get("source", "").split())
                self.line.append(f"[formula: {formula}]" if formula else "[formula]")
            else:
                self.line.append(f"[image: {alt}]" if alt else "[image]")
        elif tag in ("iframe", "video"):
            self.line.append("[video]")

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in ("td", "th") and self.cells is not None:
            self.cells.append(_SPACES.sub(" ", "".join(self.line)).strip())
            self.line = []
        elif tag == "tr" and self.cells is not None:
            self.line = [" | ".join(self.cells)]
            self.cells = None
            self._break()
        elif tag == "li":
            self.items = max(0, self.items - 1)
            self._break()
        elif tag in _BLOCKS and (self.cells is not None or self.items) and tag not in ("table", "pre", "blockquote"):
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
        elif tag in _BLOCKS or tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._break()
            if tag in ("p", "figure", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6"):
                self._blank()

    def handle_data(self, data):
        if not self.skip:
            self.line.append(data if self.pre else data.replace("\n", " "))

    def text(self) -> str:
        self.close()
        self._break()
        out, blank = [], False
        for line in self.lines:
            if line == "":
                blank = bool(out)
                continue
            if blank:
                out.append("")
            out.append(line.rstrip())
            blank = False
        return "\n".join(out).strip()


def _link(shown: str, href: str) -> str:
    core = " ".join(shown.split())
    href = href.strip()
    if not re.match(r"https?://[^/\s]+", href, re.IGNORECASE):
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
    company = _company(article)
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
        id=url.rstrip("/").rsplit("/", 1)[-1], url=url, title=_title(article["titleHtml"]), author=_alias(article.get("author")),
        published_at=_iso(article.get("timePublished")), text=plain(article["textHtml"]) or None, source=CHANNEL,
        engagement={"score": score if isinstance(score, int) and not isinstance(score, bool) else None,
                    "views": _count(stats.get("readingCount")), "bookmarks": _count(stats.get("favoritesCount")),
                    "comments": _count(stats.get("commentsCount"))},
        raw={"kind": "article", "post_type": article.get("postType"), "lang": article.get("lang"),
             "hubs": [h.get("alias") for h in hubs if h.get("alias")], "tags": [t for t in tags if t],
             "reading_time": _count(article.get("readingTime")), "company": company})


# --- comments -----------------------------------------------------------------------------------------------

def _score(ref):
    score = ref.get("score")
    return score if isinstance(score, (int, float)) and not isinstance(score, bool) else 0


def _threads(refs, root, sort) -> list[str]:
    """Thread starters: Habr's own list, sorted (stable, so equal ones keep Habr's order), then replies whose
    comment is missing from the page, each a thread of its own at the end."""
    roots = list(dict.fromkeys(c for c in root if c in refs))
    if sort == "new":
        roots.sort(key=lambda c: str(refs[c].get("timePublished") or ""), reverse=True)
    else:
        roots.sort(key=lambda c: _score(refs[c]), reverse=True)
    starters = set(roots)
    orphans = [c for c, ref in refs.items() if c not in starters and ref.get("parentId") not in refs]
    return roots + orphans


def _comments(refs, root, limit, replies, sort, url) -> tuple[list[dict], int, int]:
    """(comments in reading order, threads shown, threads in all)."""
    threads = _threads(refs, root, sort)
    items, seen = [], set()
    for start in threads[:limit]:
        if start in seen:
            continue
        seen.add(start)
        items.append(_comment(start, refs[start], None, 1, url))
        stack, under = [(c, start, 2) for c in reversed(_children(refs[start]))], 0
        while stack and under < replies:
            cid, parent, depth = stack.pop()
            if cid in seen or cid not in refs:
                continue
            seen.add(cid)
            under += 1
            items.append(_comment(cid, refs[cid], parent, depth, url))
            stack += [(c, cid, depth + 1) for c in reversed(_children(refs[cid]))]
    return items, min(limit, len(threads)), len(threads)


def _children(ref) -> list[str]:
    children = ref.get("children")
    return [c for c in children if isinstance(c, str)] if isinstance(children, list) else []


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
        state, _ = _page(client, lang, company, number, comments)
        article = _article(state, number)
    except http.HttpError as exc:
        return _envelope("read", input_, [], client, started, notes, env.error(exc.code, str(exc)))
    company = _company(article) or company
    url = _article_url(lang, company, number)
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
    refs = {str(c): r for c, r in refs.items() if isinstance(r, dict)}
    if not refs:
        notes.append("The article has no comments.")
        return _envelope("read", input_, items, client, started, notes, readable=0)
    shown, threads, total = _comments(refs, [str(c) for c in root], args.limit, args.replies, args.sort, url)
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


def _feed_item(node) -> dict | None:
    guid = (node.findtext("guid") or node.findtext("link") or "").strip().split("?", 1)[0].split("#", 1)[0]
    number = re.search(r"/(?:articles|news|posts)/(\d+)/?$", guid)
    if not guid.startswith(BASE + "/"):
        return None
    creator = " ".join((node.findtext("{http://purl.org/dc/elements/1.1/}creator") or "").split())
    author, _, rest = creator.partition(" (")
    company = rest.rstrip(")").split(",", 1)[0].strip() if rest else None
    return env.item(id=number.group(1) if number else guid, url=guid, title=_title(node.findtext("title")),
                    author=author or None, published_at=_date(node.findtext("pubDate")),
                    text=_teaser(node.findtext("description")), source=CHANNEL, engagement=None,
                    raw={"kind": "article", "company": company or None,
                         "categories": [" ".join(c.text.split()) for c in node.findall("category") if c.text]})


def _feed(client, url) -> list:
    status, headers, body = client.request_with_headers("GET", url, {"Accept": "application/rss+xml, text/xml"})
    if 300 <= status < 400:
        raise http.HttpError(f"Habr moved the feed to {_location(headers) or 'an unnamed address'}, which this plugin "
                             "does not follow")
    _status(status, headers, "feed")
    if _HTML.match(body):
        raise http.Blocked("Habr answered with a web page instead of the feed (likely an anti-bot check)")
    head = body[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in body.lower():
        raise http.HttpError("Habr's feed declares a document type or entities, which this plugin does not read")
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
    items = [item for item in map(_feed_item, nodes) if item is not None][:args.limit]
    if items:
        notes.append("Articles are newest first; read one with `habr read <link>`.")
    return _envelope("list", input_, items, client, started, notes)
