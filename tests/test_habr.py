"""`habr read` and `habr list`: Habr articles with their comments from the public article page, and Habr's RSS
feeds; end to end in the reader process and through the gate, with only the network replaced.

Requirements, in the user's terms:
- An article is named as people paste it: `habr.com/{ru,en}/articles|news|posts/<id>/`, a company blog's
  `habr.com/ru/companies/<c>/articles/<id>/`, with or without `www.`, `https://`, the language, a query or an
  anchor, or a bare id. Anything else (another Habr site such as qna.habr.com, a user page, another host) is a
  usage error before any request.
- One read is one public page: `/<lang>/[companies/<c>/]articles/<id>/comments/`, which carries the article and
  all its comments in the page's own data; with `--limit 0` the article page alone. News and posts links are
  read as articles. Habr moves a company's article to its company address: the plugin follows that one move on
  habr.com, to the same article, after waiting 10 s (robots.txt asks 10 s between requests); any other move is
  an error naming the address.
- The first item is the article: plain title, author's nickname, date, link, hubs, tags, rating, views,
  bookmarks, number of comments, reading time, company; its text as plain text (paragraphs, headings, lists,
  quotes, code as it is, table rows, links as "words (address)" only for web addresses, images and formulas
  named). The gate cuts the article at 60 000 characters, comments at 6 000, and says how long the text was.
- Comments: `--limit` threads (0-100, default 20) picked by rating (`--sort top`, default) or newest first
  (`new`), each followed by up to `--replies` replies (0-10, default 3) in the thread's order. A deleted
  comment keeps its place as "[deleted]" without an author. A broken tree (a reply whose comment is missing, a
  loop) neither hangs the read nor loses comments. A note says how many comments and threads are shown of all.
- Only nicknames leave the page: never full names, avatars or job titles.
- Errors: no article (404) and an article closed in the reader's country (451) are `not_found` and pause
  nothing; a refusal (403) is `blocked` and a 429 `rate_limited`, and both pause Habr; a page without Habr's data
  or without the article is an error, never an empty success; the page of another article is `url_mismatch`.
  A page with the article but without its comments gives the article and says the comments were not read.
- `habr list` reads a feed: `all`, `hub:<alias>`, `company:<alias>`, `user:<alias>` or such a page's link,
  `--limit` 1-100 (default 20), `--lang ru|en`. Each item: title, clean link, author's nickname (the company
  apart), date, categories, the teaser as plain text without "Read more" links, at most 300 characters. An empty
  feed is "nothing found"; a missing feed (404) is `not_found`; an HTML page instead of a feed is `blocked`.
- Every request goes to habr.com with this plugin's User-Agent, no cookies.

Fixtures (tests/fixtures/habr/) keep the structure of live pages and feeds of 19.12.2026 (page data keys,
the comment tree with its scores, dates, levels and deleted comments, the feed's markup); every nickname,
name and text in them is synthetic.
"""

import contextlib
import io
import json
from http.client import HTTPMessage
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from rsrc import http
from rsrc.channels.x import x_helpers
from socialreader import entry, gate, habr_read

FIXTURES = Path(__file__).parent / "fixtures" / "habr"
KEY = "window.__PINIA_STATE__="
ARTICLE = "1120336"   # article_comments.html, article_page.html: a company blog's article, 2 comments
BIG = "1113118"       # big_comments.html: 179 comments in 14 threads
COMPANY_URL = f"https://habr.com/ru/companies/examplecorp/articles/{ARTICLE}/"
MARKERS = ("FULLNAME_MARKER", "AVATAR_MARKER", "SPECIALITY_MARKER")


def fixture(name) -> bytes:
    return (FIXTURES / name).read_bytes()


def state_of(name) -> dict:
    text = fixture(name).decode("utf-8")
    return json.JSONDecoder().raw_decode(text, text.index(KEY) + len(KEY))[0]


def page_of(state) -> bytes:
    """A page as Habr writes one: the state as a script's JSON, followed by more script code."""
    data = json.dumps(state, ensure_ascii=False).replace("</", "<\\u002F")
    return (f"<!DOCTYPE html><html><head><script>{KEY}{data};(function(){{var s=1;}}());</script></head>"
            f"<body></body></html>").encode()


def refuse_network(*args, **kwargs):
    pytest.fail("a request was made")


class Site:
    """A fake `ctx.transport`: answers by a function of the URL, records every URL and its headers."""

    def __init__(self, answer):
        self.answer, self.urls, self.headers = answer, [], []

    def __call__(self, method, url, headers, body):
        self.urls.append(url)
        self.headers.append(dict(headers or {}))
        return self.answer(url)


def always(status, body=b"", headers=None):
    message = HTTPMessage()
    for key, value in (headers or {}).items():
        message[key] = value
    return lambda url: (status, message, body)


def run(argv, capsys, transport, slept=None):
    sleep = slept.append if slept is not None else (lambda s: None)
    code = entry.main(argv, entry.Context(environ={}, transport=transport, sleep=sleep))
    return code, json.loads(capsys.readouterr().out)


def ids(result):
    return [item["id"] for item in result["items"]]


def read(capsys, target=ARTICLE, *flags, page="article_comments.html", slept=None):
    site = Site(always(200, fixture(page)) if isinstance(page, str) else page)
    code, result = run(["habr", "read", *flags, "--", target], capsys, site, slept)
    return code, result, site


# --- input --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("target, url", [
    (ARTICLE, f"https://habr.com/ru/articles/{ARTICLE}/comments/"),
    (f"https://habr.com/ru/articles/{ARTICLE}/", f"https://habr.com/ru/articles/{ARTICLE}/comments/"),
    (f"habr.com/ru/articles/{ARTICLE}", f"https://habr.com/ru/articles/{ARTICLE}/comments/"),
    (f"http://habr.com/articles/{ARTICLE}/", f"https://habr.com/ru/articles/{ARTICLE}/comments/"),
    (f"https://www.habr.com/en/articles/{ARTICLE}/?utm_source=x#comment_5",
     f"https://habr.com/en/articles/{ARTICLE}/comments/"),
    (f"https://habr.com/ru/articles/{ARTICLE}/comments/", f"https://habr.com/ru/articles/{ARTICLE}/comments/"),
    (f"https://habr.com/ru/news/{ARTICLE}/", f"https://habr.com/ru/articles/{ARTICLE}/comments/"),
    (f"https://habr.com/ru/posts/{ARTICLE}/", f"https://habr.com/ru/articles/{ARTICLE}/comments/"),
    (COMPANY_URL, COMPANY_URL + "comments/"),
    (f"https://habr.com/ru/companies/examplecorp/news/{ARTICLE}/", f"https://habr.com/ru/articles/{ARTICLE}/comments/"),
])
def test_every_link_form_reads_one_page(target, url, capsys):
    code, result, site = read(capsys, target)
    assert code == 0 and result["ok"] and site.urls == [url]


@pytest.mark.parametrize("target", [
    "https://qna.habr.com/q/123456", "https://career.habr.com/vacancies/1000", "https://habr.com/ru/users/alice/",
    "https://habr.com/ru/hubs/python/", "https://example.com/ru/articles/1120336/",
    "https://habr.com.example.com/ru/articles/1120336/", "https://example.com/habr.com/ru/articles/1120336/",
    "abc", "0", "12345678901", "-5", "https://habr.com/ru/articles/abc/",
])
def test_anything_but_an_article_is_a_usage_error_before_any_request(target, capsys):
    code, result = run(["habr", "read", "--", target], capsys, refuse_network)
    assert code == 2 and result["error"]["code"] == "usage"


def test_another_habr_site_is_named_in_the_refusal(capsys):
    code, result = run(["habr", "read", "--", "https://qna.habr.com/q/123456"], capsys, refuse_network)
    assert code == 2 and "not Q&A" in result["error"]["message"]


@pytest.mark.parametrize("flags", [["--limit", "-1"], ["--limit", "101"], ["--replies", "-1"], ["--replies", "11"]])
def test_read_limits_out_of_range_are_usage_errors(flags, capsys):
    code, result = run(["habr", "read", *flags, "--", ARTICLE], capsys, refuse_network)
    assert code == 2 and result["error"]["code"] == "usage"


@pytest.mark.parametrize("flags", [["--limit", "1"], ["--limit", "100"], ["--replies", "0"], ["--replies", "10"]])
def test_read_limits_at_the_edges_are_accepted(flags, capsys):
    code, result, _ = read(capsys, ARTICLE, *flags)
    assert code == 0 and result["ok"]


def test_limit_zero_reads_only_the_article_page_in_one_request_without_a_pause(capsys):
    slept = []
    code, result, site = read(capsys, ARTICLE, "--limit", "0", page="article_page.html", slept=slept)
    assert code == 0 and site.urls == [f"https://habr.com/ru/articles/{ARTICLE}/"] and slept == []
    assert ids(result) == [ARTICLE]


@pytest.mark.parametrize("flags", [["--limit", "0"], ["--limit", "101"]])
def test_list_limits_out_of_range_are_usage_errors(flags, capsys):
    code, result = run(["habr", "list", *flags, "--", "all"], capsys, refuse_network)
    assert code == 2 and result["error"]["code"] == "usage"


# --- the article --------------------------------------------------------------------------------------------

def test_the_article_comes_first_with_its_fields(capsys):
    code, result, _ = read(capsys)
    article = result["items"][0]
    assert article["id"] == ARTICLE and article["url"] == COMPANY_URL and article["source"] == "habr"
    assert article["title"] == "Пример статьи: кеш & LLM"
    assert article["author"] == "sample_author" and article["published_at"] == "2026-12-18T07:01:22Z"
    assert article["engagement"] == {"score": 24, "views": 1051, "bookmarks": 15, "comments": 2}
    raw = article["raw"]
    assert raw["kind"] == "article" and raw["post_type"] == "article" and raw["company"] == "examplecorp"
    assert "examplecorp" in raw["hubs"] and raw["tags"] == ["кеш", "llm"] and raw["reading_time"] == 10


def test_the_article_html_becomes_plain_text(capsys):
    _, result, _ = read(capsys)
    text = result["items"][0]["text"]
    for part in ("## Зачем это всё", "Первый абзац с жирным и курсивом", "документацию (https://example.org/doc)",
                 "[image: Схема кеша]", "Подпись к схеме", "[formula: E=mc^2]", "- пункт один\n- пункт два",
                 "> Цитата из источника.", "def f(x):\n    return x  # отступ сохранён", "Метод | Время",
                 "кешем | 3 с", "### Итог", "Последний абзац."):
        assert part in text, part
    assert text.count("https://example.org/raw") == 1
    assert "<" not in text and "&nbsp;" not in text


def test_links_that_are_not_web_addresses_keep_only_their_words(capsys):
    _, result, _ = read(capsys)
    text = result["items"][0]["text"]
    assert "кнопка" in text and "данные" in text and "своя" in text
    assert "javascript:" not in text and "data:" not in text and "/ru/articles/1/" not in text


def article_state(name="article_comments.html", aid=ARTICLE, **changes):
    state = state_of(name)
    state["articlesList"]["articlesList"][aid].update(changes)
    return state


def test_the_reader_does_not_cut_the_article_and_the_gate_cuts_it_at_60000(capsys, tmp_path):
    body = page_of(article_state(textHtml="<p>" + "а" * 70000 + "</p>"))
    _, result, _ = read(capsys, ARTICLE, "--limit", "0", page=always(200, body))
    assert len(result["items"][0]["text"]) == 70000
    result, code = gate_run(["habr", "read", "--limit", "0", ARTICLE], tmp_path, InProcess(always(200, body)),
                            settings={"inline_limit_bytes": 10_000_000})
    text = result["items"][0]["text"]
    assert code == 0 and text.startswith("а" * 60000) and "60000 of 70000 characters" in text


def test_the_gate_cuts_a_long_comment_at_6000(tmp_path):
    state = state_of("article_comments.html")
    refs = state["comments"]["articleComments"][ARTICLE]["refs"]
    first = next(iter(refs))
    refs[first]["message"] = "<p>" + "б" * 7000 + "</p>"
    result, code = gate_run(["habr", "read", ARTICLE], tmp_path, InProcess(always(200, page_of(state))),
                            settings={"inline_limit_bytes": 10_000_000})
    comment = next(i for i in result["items"] if i["id"] == first)
    assert code == 0 and comment["text"].startswith("б" * 6000) and "6000 of 7000 characters" in comment["text"]


def test_a_poll_regional_restrictions_and_closed_comments_are_said(capsys):
    body = page_of(article_state(polls=[{"id": "1"}], hasRegionalRestrictions=True,
                                 commentsEnabled={"status": False, "reason": None}))
    _, result, _ = read(capsys, page=always(200, body))
    notes = " ".join(result["meta"]["notes"])
    assert "poll" in notes and "region" in notes and "closed" in notes


# --- comments -----------------------------------------------------------------------------------------------

def comment_ids(result):
    return ids(result)[1:]


def test_top_picks_threads_by_rating_with_replies_in_thread_order(capsys):
    _, result, _ = read(capsys, BIG, "--limit", "2", "--replies", "5", page="big_comments.html")
    assert comment_ids(result) == ["30682374", "30682470",
                                   "30682848", "30682876", "30685426", "30686866", "30687792", "30735352"]
    depths = [i["raw"]["depth"] for i in result["items"][1:]]
    assert depths == [1, 2, 1, 2, 2, 3, 4, 5]


def test_threads_with_the_same_rating_keep_habrs_order(capsys):
    _, result, _ = read(capsys, BIG, "--limit", "7", "--replies", "0", page="big_comments.html")
    assert comment_ids(result) == ["30682374", "30682848", "30682580", "30682340", "30682438", "30682872", "30682926"]


def test_new_picks_the_newest_threads(capsys):
    _, result, _ = read(capsys, BIG, "--limit", "3", "--replies", "0", "--sort", "new", page="big_comments.html")
    assert comment_ids(result) == ["30683024", "30683010", "30682958"]


def test_replies_zero_gives_threads_only(capsys):
    _, result, _ = read(capsys, BIG, "--limit", "100", "--replies", "0", page="big_comments.html")
    assert len(result["items"]) == 1 + 14 and all(i["raw"]["kind"] == "comment" for i in result["items"][1:])


def test_a_note_says_how_much_is_shown_and_meta_counts_all_comments(capsys):
    _, result, _ = read(capsys, BIG, "--limit", "3", "--replies", "2", page="big_comments.html")
    shown = len(result["items"]) - 1
    assert result["meta"]["readable_comments"] == 179
    assert any(f"{shown} of 179 comments" in n and "3 of 14 threads" in n for n in result["meta"]["notes"])


def test_a_deleted_comment_keeps_its_place_without_an_author(capsys):
    # Habr's own deleted comment (status author_comments_deleted, author null, a placeholder text) with its reply.
    big = state_of("big_comments.html")["comments"]["articleComments"][BIG]["refs"]
    deleted, reply = big["30685290"], big["30685442"]
    assert deleted["author"] is None and deleted["status"] != "published"
    state = state_of("article_comments.html")
    parent = {**next(iter(state["comments"]["articleComments"][ARTICLE]["refs"].values())),
              "id": "1", "parentId": None, "children": ["30685290"]}
    deleted = {**deleted, "parentId": "1", "children": ["30685442"]}
    reply = {**reply, "parentId": "30685290", "children": []}
    state["comments"]["articleComments"][ARTICLE] = {"refs": {"1": parent, "30685290": deleted, "30685442": reply},
                                                     "root": ["1"], "cacheKey": "x"}
    _, result, _ = read(capsys, ARTICLE, "--replies", "10", page=always(200, page_of(state)))
    assert comment_ids(result) == ["1", "30685290", "30685442"]
    shown = result["items"][2]
    assert shown["author"] is None and shown["text"] == "[deleted]" and shown["raw"]["depth"] == 2
    assert result["items"][3]["author"] and result["items"][3]["raw"]["parent_id"] == "30685290"


def test_comment_fields(capsys):
    _, result, _ = read(capsys)
    first, second = result["items"][1:]
    for item in (first, second):
        assert item["url"] == f"{COMPANY_URL}comments/#comment_{item['id']}" and item["source"] == "habr"
        assert item["author"].startswith("reader") or item["author"] == "sample_author"
        assert item["published_at"].endswith("Z") and "мнение" in item["text"] and "<" not in item["text"]
        assert item["raw"]["kind"] == "comment" and item["raw"]["parent_id"] is None and item["raw"]["depth"] == 1
        assert isinstance(item["engagement"]["score"], int)


def tiny(refs, root):
    """A state with the article of article_comments.html and this comment tree."""
    state = state_of("article_comments.html")
    template = next(iter(state["comments"]["articleComments"][ARTICLE]["refs"].values()))
    full = {}
    for cid, (parent, children) in refs.items():
        full[cid] = {**template, "id": cid, "parentId": parent, "children": children, "score": 0,
                     "message": f"<p>текст {cid}</p>"}
    state["comments"]["articleComments"][ARTICLE] = {"refs": full, "root": root, "cacheKey": "x"}
    return page_of(state)


def test_a_loop_in_the_tree_neither_hangs_nor_repeats(capsys):
    body = tiny({"1": (None, ["2"]), "2": ("1", ["3"]), "3": ("2", ["1", "2"])}, ["1"])
    _, result, _ = read(capsys, ARTICLE, "--replies", "10", page=always(200, body))
    assert comment_ids(result) == ["1", "2", "3"]


def test_a_reply_without_its_comment_becomes_a_thread_at_the_end(capsys):
    body = tiny({"1": (None, ["2"]), "2": ("1", []), "7": ("999", ["8"]), "8": ("7", [])}, ["1"])
    _, result, _ = read(capsys, ARTICLE, "--replies", "10", page=always(200, body))
    assert comment_ids(result) == ["1", "2", "7", "8"]
    assert result["items"][3]["raw"]["kind"] == "comment"
    assert any("2 threads" in n for n in result["meta"]["notes"])


def test_a_child_listed_but_missing_is_skipped(capsys):
    body = tiny({"1": (None, ["404", "2"]), "2": ("1", [])}, ["1", "nope"])
    _, result, _ = read(capsys, ARTICLE, "--replies", "10", page=always(200, body))
    assert comment_ids(result) == ["1", "2"]


def test_no_comments_is_said_and_still_one_request(capsys):
    state = state_of("article_comments.html")
    state["comments"]["articleComments"][ARTICLE] = {"refs": {}, "root": [], "cacheKey": "x"}
    code, result, site = read(capsys, page=always(200, page_of(state)))
    assert code == 0 and ids(result) == [ARTICLE] and len(site.urls) == 1
    assert any("no comments" in n for n in result["meta"]["notes"])


def test_only_nicknames_leave_the_page(tmp_path):
    result, code = gate_run(["habr", "read", "--limit", "100", "--replies", "10", BIG], tmp_path,
                            InProcess(always(200, fixture("big_comments.html"))), settings={"inline_limit_bytes": 1000})
    saved = Path(result["meta"]["output_file"]).read_text(encoding="utf-8")
    assert code == 0 and result["meta"]["items_in_file"] > 15 and "big_author" in saved
    assert not any(marker in saved for marker in MARKERS)


# --- errors -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status, word", [(404, "no article"), (451, "region")])
def test_a_missing_or_regionally_closed_article_is_not_found(status, word, capsys):
    code, result, _ = read(capsys, page=always(status, fixture("not_found.html")))
    assert code == 1 and result["error"]["code"] == "not_found" and word in result["error"]["message"]


def test_a_page_without_habrs_data_is_an_error_not_an_empty_success(capsys):
    code, result, _ = read(capsys, page=always(200, b"<!DOCTYPE html><html><body>hello</body></html>"))
    assert code == 1 and result["error"]["code"] == "upstream_error" and "changed" in result["error"]["message"]


def test_a_page_without_the_article_is_an_error(capsys):
    code, result, _ = read(capsys, page=always(200, fixture("not_found.html")))
    assert code == 1 and result["error"]["code"] == "upstream_error"


def test_the_page_of_another_article_is_url_mismatch(capsys):
    code, result, _ = read(capsys, "555", page="article_comments.html")
    assert code == 1 and result["error"]["code"] == "url_mismatch"


def test_an_article_without_its_text_is_an_error(capsys):
    state = article_state()
    del state["articlesList"]["articlesList"][ARTICLE]["textHtml"]
    code, result, _ = read(capsys, page=always(200, page_of(state)))
    assert code == 1 and result["error"]["code"] == "upstream_error"


def test_broken_page_data_is_an_error(capsys):
    body = fixture("article_comments.html").replace(KEY.encode() + b"{", KEY.encode() + b"{{", 1)
    code, result, _ = read(capsys, page=always(200, body))
    assert code == 1 and result["error"]["code"] == "upstream_error"


def test_a_server_error_is_upstream_error(capsys):
    code, result, _ = read(capsys, page=always(503, b"<html>busy</html>"))
    assert code == 1 and result["error"]["code"] == "upstream_error" and "503" in result["error"]["message"]


def test_comments_missing_from_the_page_give_the_article_and_say_so(tmp_path):
    state = state_of("article_comments.html")
    state["comments"] = {"articleComments": {}}
    result, code = gate_run(["habr", "read", ARTICLE], tmp_path, InProcess(always(200, page_of(state))))
    assert code == 1 and [i["id"] for i in result["items"]] == [ARTICLE]
    assert result["error"]["code"] == "upstream_error" and result["meta"]["partial"] is True
    assert any("comments" in n and "not read" in n for n in result["meta"]["notes"])


# --- the move to a company's address (robots.txt: Crawl-delay 10) ------------------------------------------

def moved(location):
    first = {"done": False}

    def answer(url):
        if not first["done"]:
            first["done"] = True
            return always(302, b"", {"Location": location})(url)
        return always(200, fixture("article_comments.html"))(url)
    return answer


def test_the_move_to_the_company_address_is_followed_once_after_ten_seconds(capsys):
    slept = []
    code, result, site = read(capsys, ARTICLE, page=moved(COMPANY_URL + "comments/"), slept=slept)
    assert code == 0 and site.urls == [f"https://habr.com/ru/articles/{ARTICLE}/comments/", COMPANY_URL + "comments/"]
    assert len(slept) == 1 and 9 < slept[0] <= habr_read.PAUSE == 10


@pytest.mark.parametrize("location", [
    "https://example.com/ru/companies/examplecorp/articles/1120336/comments/",
    "https://habr.com/ru/companies/examplecorp/articles/999/comments/",
    "https://habr.com/ru/auth/login/",
    "/ru/companies/examplecorp/articles/1120336/comments/x",
])
def test_any_other_move_is_an_error_naming_the_address(location, capsys):
    code, result, site = read(capsys, ARTICLE, page=always(302, b"", {"Location": location}))
    assert code == 1 and result["error"]["code"] == "upstream_error" and len(site.urls) == 1
    assert location in result["error"]["message"]


def test_a_second_move_is_not_followed(capsys):
    code, result, site = read(capsys, ARTICLE, page=always(302, b"", {"Location": COMPANY_URL + "comments/"}))
    assert code == 1 and result["error"]["code"] == "upstream_error" and len(site.urls) == 2


# --- habr list ----------------------------------------------------------------------------------------------

def listing(capsys, target, *flags, body=None, status=200):
    site = Site(always(status, fixture("feed.xml") if body is None else body))
    code, result = run(["habr", "list", *flags, "--", target], capsys, site)
    return code, result, site


@pytest.mark.parametrize("target, flags, path, lang, limit", [
    ("all", [], "/ru/rss/articles/", "ru", "20"),
    ("hub:python", ["--limit", "5"], "/ru/rss/hubs/python/articles/", "ru", "5"),
    ("company:examplecorp", ["--lang", "en"], "/en/rss/companies/examplecorp/articles/", "en", "20"),
    ("user:alice_1", [], "/ru/rss/users/alice_1/publications/articles/", "ru", "20"),
    ("https://habr.com/ru/hubs/python/articles/", [], "/ru/rss/hubs/python/articles/", "ru", "20"),
    ("https://habr.com/en/companies/examplecorp/articles/", [], "/en/rss/companies/examplecorp/articles/", "en", "20"),
    ("habr.com/ru/users/alice_1/", [], "/ru/rss/users/alice_1/publications/articles/", "ru", "20"),
    ("https://habr.com/en/hubs/python/", ["--lang", "ru"], "/ru/rss/hubs/python/articles/", "ru", "20"),
])
def test_each_feed_target_asks_its_address(target, flags, path, lang, limit, capsys):
    code, result, site = listing(capsys, target, *flags)
    url = urlsplit(site.urls[0])
    assert code == 0 and len(site.urls) == 1 and url.netloc == "habr.com" and url.path == path
    assert parse_qs(url.query) == {"fl": [lang], "limit": [limit]}


@pytest.mark.parametrize("target", ["hub:", "hub:a/b", "tag:python", "user:" + "a" * 65, "python", "",
                                    "https://qna.habr.com/q/1", "https://habr.com/ru/articles/1120336/",
                                    "https://example.com/ru/hubs/python/"])
def test_anything_but_a_feed_is_a_usage_error_before_any_request(target, capsys):
    code, result = run(["habr", "list", "--", target], capsys, refuse_network)
    assert code == 2 and result["error"]["code"] == "usage"


def test_feed_items(capsys):
    code, result, _ = listing(capsys, "all")
    items = result["items"]
    assert code == 0 and len(items) == 20
    first, second = items[0], items[1]
    assert first["title"] == "Статья номер 0 & кое-что" and first["id"] == "1120000"
    assert first["url"] == "https://habr.com/ru/companies/examplecorp/articles/1120000/"
    assert first["author"] == "author00" and first["raw"]["company"] == "Пример"
    assert second["author"] == "author01" and second["raw"]["company"] is None
    assert first["published_at"] == "2026-12-18T07:01:22Z" and first["raw"]["categories"] == ["кеш", "llm"]
    assert first["source"] == "habr" and first["raw"]["kind"] == "article"
    for item in items:
        assert "Читать далее" not in item["text"] and "Подробнее" not in item["text"]
        assert "utm_" not in json.dumps(item, ensure_ascii=False) and "<" not in item["text"]
        assert len(item["text"]) <= 300
    assert first["text"].endswith("…") and second["text"].startswith("Длинный анонс статьи.")


def test_an_empty_feed_is_nothing_found(capsys):
    code, result, _ = listing(capsys, "user:alice_1", body=fixture("feed_empty.xml"))
    assert code == 66 and result["ok"] and not result["items"]


def test_a_missing_feed_is_not_found(capsys):
    code, result, _ = listing(capsys, "hub:nohub", body=fixture("feed_404.html"), status=404)
    assert code == 1 and result["error"]["code"] == "not_found"


def test_an_html_page_instead_of_a_feed_is_blocked(capsys):
    code, result, _ = listing(capsys, "all", body=b"<!DOCTYPE html><html><body>check</body></html>")
    assert code == 1 and result["error"]["code"] == "blocked"


@pytest.mark.parametrize("body", [
    b'<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY x "y">]><rss><channel></channel></rss>',
    b'<?xml version="1.0"?><rss><channel><item><title>&x;</title></item></channel></rss>',
    b'<?xml version="1.0"?><rss><channel><item>',
])
def test_a_feed_with_entities_or_broken_xml_is_an_error(body, capsys):
    code, result, _ = listing(capsys, "all", body=body)
    assert code == 1 and result["error"]["code"] == "upstream_error"


# --- the production path ------------------------------------------------------------------------------------

@pytest.mark.parametrize("argv", [["habr", "read", "--", ARTICLE], ["habr", "list", "--", "all"]])
def test_production_requests_go_once_to_habr_with_our_agent_no_cookies_no_redirect(argv, monkeypatch, capsys):
    seen = []

    def fake(method, url, headers, body, *, limit=None):
        seen.append((url, dict(headers or {})))
        message = HTTPMessage()
        message["Location"] = "https://example.com/elsewhere"
        return 302, message, b""

    monkeypatch.setattr(http, "single_hop_response", fake)
    code = entry.main(argv, entry.Context(environ={}, sleep=lambda s: None))
    result = json.loads(capsys.readouterr().out)
    assert code == 1 and result["error"]["code"] == "upstream_error" and len(seen) == 1
    url, headers = seen[0]
    assert urlsplit(url).netloc == "habr.com" and urlsplit(url).scheme == "https"
    assert [v for k, v in headers.items() if k.lower() == "user-agent"] == [x_helpers.USER_AGENT]
    assert not any(k.lower() == "cookie" for k in headers)


# --- through the gate ---------------------------------------------------------------------------------------

class InProcess:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    def __call__(self, argv, env, timeout):
        self.calls += 1
        site = Site(self.answers.pop(0))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = entry.main(argv, entry.Context(environ={}, transport=site, sleep=lambda s: None))
        return code, out.getvalue().encode()


def gate_run(argv, home, reader, settings=None):
    if settings:
        (home / f"{gate.NAME}.json").write_text(json.dumps(settings), encoding="utf-8")
    return gate.run_action(argv, {"HERMES_HOME": str(home)}, reader=reader, clock=lambda: 1_800_000_000.0,
                           sleep=lambda s: None)


def test_through_the_gate_the_source_is_habr_and_text_is_cleaned(tmp_path):
    state = article_state(titleHtml="Заго​ловок\x1b[31m")
    result, code = gate_run(["habr", "read", "--limit", "0", ARTICLE], tmp_path, InProcess(always(200, page_of(state))))
    assert code == 0 and result["channel"] == "habr" and result["items"][0]["title"] == "Заголовок"
    assert result["meta"]["sources"]["habr-pages"]["status"] == "ok"


def test_a_missing_article_pauses_nothing_and_the_next_read_goes_out(tmp_path):
    reader = InProcess(always(404, fixture("not_found.html")), always(200, fixture("article_comments.html")))
    first, _ = gate_run(["habr", "read", "555"], tmp_path, reader)
    second, code = gate_run(["habr", "read", ARTICLE], tmp_path, reader)
    assert first["error"]["code"] == "not_found" and reader.calls == 2 and code == 0


def test_a_regionally_closed_article_pauses_nothing(tmp_path):
    reader = InProcess(always(451, b"<html></html>"), always(200, fixture("feed.xml")))
    first, _ = gate_run(["habr", "read", "555"], tmp_path, reader)
    second, code = gate_run(["habr", "list", "all"], tmp_path, reader)
    assert first["error"]["code"] == "not_found" and reader.calls == 2 and code == 0


@pytest.mark.parametrize("status, error", [(403, "blocked"), (429, "rate_limited")])
def test_a_refusal_pauses_habr_and_nothing_goes_out_until_it_ends(status, error, tmp_path):
    reader = InProcess(always(status, b"<html>no</html>"))
    first, _ = gate_run(["habr", "read", ARTICLE], tmp_path, reader)
    assert first["error"]["code"] == error
    paused, code = gate_run(["habr", "list", "all"], tmp_path, reader)
    assert reader.calls == 1 and code == 1 and paused["error"]["code"] == error
    assert paused["meta"]["sources"] == {"habr-pages": {"status": "skipped", "ms": None, "error_code": error,
                                                        "tries": 0}}


def test_an_html_feed_pauses_habr(tmp_path):
    reader = InProcess(always(200, b"<!DOCTYPE html><html></html>"))
    first, _ = gate_run(["habr", "list", "all"], tmp_path, reader)
    paused, _ = gate_run(["habr", "read", ARTICLE], tmp_path, reader)
    assert first["error"]["code"] == "blocked" and reader.calls == 1 and paused["error"]["code"] == "blocked"


def answering(result, code=66):
    def reader(argv, env, timeout):
        return code, (json.dumps(result) + "\n").encode()
    return reader


def test_an_empty_read_is_an_error_but_an_empty_list_is_nothing_found(tmp_path):
    empty = {"ok": True, "channel": "habr", "action": "read", "input": {"id": ARTICLE}, "backend": "habr-pages",
             "items": [], "meta": {"attempts": [], "notes": []}, "error": None}
    result, code = gate_run(["habr", "read", ARTICLE], tmp_path, answering(empty))
    assert not result["ok"] and code == 1 and result["error"]["code"] == "upstream_error"
    result, code = gate_run(["habr", "list", "all"], tmp_path, answering({**empty, "action": "list"}))
    assert result["ok"] and code == 66


@pytest.mark.parametrize("argv", [["habr", "list"], ["habr", "read"]])
def test_without_a_target_the_gate_answers_usage(argv, tmp_path):
    result, code = gate_run(argv, tmp_path, InProcess())
    assert code == 2 and result["error"]["code"] == "usage"


@pytest.mark.parametrize("argv, flag", [
    (["habr", "read", ARTICLE, "--lang", "en"], "--lang"),
    (["habr", "list", "all", "--sort", "top"], "--sort"),
    (["habr", "read", ARTICLE, "--sort", "old"], "--sort"),
])
def test_flags_outside_the_table_are_refused_by_the_gate(argv, flag, tmp_path):
    result, code = gate_run(argv, tmp_path, InProcess())
    assert code == 2 and result["error"]["code"] == "usage" and flag in result["error"]["message"]


def test_a_large_list_goes_to_a_file(tmp_path):
    result, code = gate_run(["habr", "list", "--limit", "25", "all"], tmp_path, InProcess(always(200, fixture("feed.xml"))),
                            settings={"inline_limit_bytes": 2000})
    saved = json.loads(Path(result["meta"]["output_file"]).read_text(encoding="utf-8"))
    assert code == 0 and result["meta"]["items_in_file"] == 25 and len(saved["items"]) == 25


def test_habr_is_a_known_channel_for_channels_off(tmp_path):
    result, code = gate_run(["habr", "list", "all"], tmp_path, InProcess(), settings={"channels_off": ["habr"]})
    assert code == 2 and result["error"]["code"] == "config"
