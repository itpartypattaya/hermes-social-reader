"""`telegram read` and `telegram search`: public channels from their open web preview (t.me/s/<channel>), end to
end in the reader process and through the gate, with only the network replaced.

Requirements, in the user's terms:
- A channel is named as people write it: `channel`, `@channel`, `t.me/channel`, `t.me/s/channel` (also on
  telegram.me), and one post as `t.me/channel/123` or `channel/123`. Invite links (`+...`, `joinchat/...`),
  private-channel links (`c/<id>`), extra path segments and names Telegram cannot have are a usage error before
  any request. Groups, comments and private channels are not read.
- `--limit` is 1-100 (default 20), `--before` a post number; both only for a channel, not for one post.
- Every request goes to t.me with this plugin's User-Agent and never follows a redirect: Telegram answers a
  channel that does not exist or has its preview turned off with a redirect, and that is `not_found`, which pauses
  nothing. A 429 is `rate_limited` and pauses Telegram, with no request until the pause ends.
- A channel read returns its latest posts newest first; more than one page (about 20 posts) is read by going to
  older pages, at most 5 pages, with a pause between pages. `--before` starts below that post.
- A post's text keeps its line breaks and full link addresses; a forwarded post says it is forwarded (and from
  whom when the preview shows it); a reply names the post it answers, without its text; photos, videos, files and
  media the preview cannot show are named in the text; a poll gives its question, options and shares; views like
  "1.2K" become numbers. Nothing is downloaded.
- One post is read through its embed page; a post the preview does not have is `not_found`, and an empty answer
  for one post is an error, while an empty channel page or an empty search is "nothing found" (exit 66).
- A post the web preview does not show (Telegram opens it only in its app) is never passed off as read: its text
  says so, the answer is partial and a note says which posts. For one post the text of its link preview (the start
  of the post) is fetched from the post's public page and marked as such; a list or a search does not fetch it.
- A page without Telegram's post list is an error ("the layout changed"), never an empty success.
- Search sends the words percent-encoded and returns matching posts newest first.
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
from socialreader import entry, gate, telegram_read

FIXTURES = Path(__file__).parent / "fixtures" / "telegram"
HIDDEN = "[post not shown: Telegram opens it only in its app]"
FROM_PREVIEW = "[text from the post's link preview, about the first 1000 characters; the whole post opens in Telegram]"
BIO = "Sample channel description"  # what t.me puts in a page's description when there is no such post


def html(name):
    return (FIXTURES / name).read_bytes()


def refuse_network(*args, **kwargs):
    pytest.fail("a request was made")


class Site:
    """A fake `ctx.transport`: answers by a function of the URL, records every URL."""

    def __init__(self, answer):
        self.answer, self.urls = answer, []

    def __call__(self, method, url, headers, body):
        self.urls.append(url)
        return self.answer(url)


def pages(mapping):
    """Answer by path and query: {"/s/telegram": "feed.html", "/s/telegram?before=441": ...}."""
    def answer(url):
        parts = urlsplit(url)
        key = parts.path + (f"?{parts.query}" if parts.query else "")
        name = mapping.get(key)
        return (200, html(name)) if name else (404, b"")
    return answer


def run(argv, capsys, transport, slept=None):
    sleep = slept.append if slept is not None else (lambda s: None)
    code = entry.main(argv, entry.Context(environ={}, transport=transport, sleep=sleep))
    return code, json.loads(capsys.readouterr().out)


def ids(result):
    return [item["id"] for item in result["items"]]


# --- input ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("telegram", ("telegram", None)), ("@telegram", ("telegram", None)), ("t.me/telegram", ("telegram", None)),
    ("https://t.me/telegram", ("telegram", None)), ("https://t.me/s/telegram", ("telegram", None)),
    ("https://t.me/s/telegram/", ("telegram", None)), ("https://telegram.me/telegram", ("telegram", None)),
    ("https://t.me/telegram/460", ("telegram", 460)), ("t.me/telegram/460?single", ("telegram", 460)),
    ("https://t.me/s/telegram/460", ("telegram", 460)), ("telegram/460", ("telegram", 460)),
    ("Durov_Russia", ("durov_russia", None)), (" @telegram ", ("telegram", None)),
])
def test_channels_and_posts_as_people_write_them(value, expected):
    assert telegram_read.parse_target(value) == expected


@pytest.mark.parametrize("value", [
    "", "@", "t.me/+AbCdEf123", "https://t.me/+AbCdEf123", "https://t.me/joinchat/AbCdEf123",
    "https://t.me/c/1234567890/5", "https://t.me/telegram/460/extra", "https://t.me/telegram/abc",
    "https://example.com/telegram", "https://t.me.example.com/telegram", "tel", "1telegram", "tele gram",
    "telegram_", "a" * 33, "https://t.me/s/", "https://t.me/telegram/0",
])
def test_anything_else_is_refused(value):
    assert telegram_read.parse_target(value) is None


@pytest.mark.parametrize("argv, words", [
    (["telegram", "read", "https://t.me/+AbCdEf123"], "invite"),
    (["telegram", "read", "https://t.me/joinchat/AbCdEf123"], "invite"),
    (["telegram", "read", "https://t.me/c/1234567890/5"], "private"),
    (["telegram", "read", "tele gram"], "not a public Telegram channel"),
    (["telegram", "read", "--limit", "0", "--", "telegram"], "--limit"),
    (["telegram", "read", "--limit", "101", "--", "telegram"], "--limit"),
    (["telegram", "read", "--before", "0", "--", "telegram"], "--before"),
    (["telegram", "read", "--limit", "5", "--", "https://t.me/telegram/460"], "one post"),
    (["telegram", "search", "--", "https://t.me/telegram/460", "stories"], "channel"),
    (["telegram", "search", "--", "telegram", "   "], "words"),
])
def test_bad_input_is_a_usage_error_without_a_request(argv, words, capsys):
    code, result = run(argv, capsys, refuse_network)
    assert code == 2 and result["error"]["code"] == "usage" and words in result["error"]["message"]


# --- a channel --------------------------------------------------------------------------------------------

def test_a_channel_read_asks_t_me_once_for_one_page_and_returns_newest_first(capsys):
    site = Site(pages({"/s/telegram": "feed.html"}))
    code, result = run(["telegram", "read", "--", "@telegram"], capsys, site)
    assert code == 0 and len(site.urls) == 1
    parts = urlsplit(site.urls[0])
    assert parts.scheme == "https" and parts.netloc == "t.me" and parts.path == "/s/telegram" and not parts.query
    assert ids(result) == [f"telegram/{n}" for n in range(460, 440, -1)]
    assert result["backend"] == "t.me-preview" and result["action"] == "read"


def test_a_post_carries_its_link_date_views_and_full_links(capsys):
    _, result = run(["telegram", "read", "--", "telegram"], capsys, Site(pages({"/s/telegram": "feed.html"})))
    post = result["items"][0]
    assert post["url"] == "https://t.me/telegram/460" and post["source"] == "telegram"
    assert post["published_at"] == "2026-08-26T19:12:34Z"
    assert post["engagement"]["views"] == 3_280_000
    assert post["author"] == "telegram" and post["raw"]["channel_title"] == "Telegram News"
    text = post["text"]
    assert text.startswith("For all the info from today's update and a look back at 13 years of Telegram features")
    assert "\nhttps://telegram.org/blog/welcome-messages-buttons-TG-13\n" in text
    assert "1 (https://t.me/telegram/455)" in text
    assert "[link card] Welcome Messages, Buttons in Messages and Signed Gifts: " \
           "https://telegram.org/blog/welcome-messages-buttons-TG-13" in text
    assert "Open this link" not in text


def test_a_video_is_named_once_without_the_browser_fallback_notice(capsys):
    # The preview puts a "not supported in your browser" block inside every video player: that is not a medium
    # the preview hides, so the text says [video] only.
    _, result = run(["telegram", "read", "--", "telegram"], capsys, Site(pages({"/s/telegram": "feed.html"})))
    video = next(i for i in result["items"] if i["id"] == "telegram/459")
    assert video["text"].startswith("[video]\n\nSigned Gifts.") and "[media" not in video["text"]


def test_more_posts_than_a_page_are_read_from_older_pages_with_a_pause(capsys):
    site = Site(pages({"/s/telegram": "feed.html", "/s/telegram?before=441": "feed_before_441.html"}))
    slept = []
    _, result = run(["telegram", "read", "--limit", "30", "--", "telegram"], capsys, site, slept)
    assert len(site.urls) == 2 and urlsplit(site.urls[1]).query == "before=441"
    # 434 is missing from the channel (deleted): the page goes from 433 to 435
    assert ids(result) == [f"telegram/{n}" for n in range(460, 429, -1) if n != 434]
    assert slept and all(s > 0 for s in slept)


def test_a_later_page_that_fails_keeps_the_posts_read_before_it(capsys):
    site = Site(lambda url: (429, b"") if "before=" in url else (200, html("feed.html")))
    code, result = run(["telegram", "read", "--limit", "30", "--", "telegram"], capsys, site)
    assert len(result["items"]) == 20 and result["error"]["code"] == "rate_limited" and code == 1


def endless(url):
    """A long channel, in the page markup's skeleton: 20 posts below `before` and a link to older ones."""
    query = parse_qs(urlsplit(url).query)
    top = int(query.get("before", ["10000"])[0])
    posts = "".join(f'<div class="tgme_widget_message_wrap"><div class="tgme_widget_message js-widget_message" '
                    f'data-post="telegram/{n}"><div class="tgme_widget_message_text js-message_text">post {n}</div>'
                    f'</div></div>' for n in range(top - 15, top))
    return 200, (f'<section class="tgme_channel_history js-message_history"><a class="tme_messages_more '
                 f'js-messages_more" data-before="{top - 15}"></a>{posts}</section>').encode()


def test_reading_stops_after_five_pages(capsys):
    site = Site(endless)
    _, result = run(["telegram", "read", "--limit", "100", "--", "telegram"], capsys, site)
    assert len(site.urls) == 5 and len(result["items"]) == 75
    assert any("5 pages" in note and "--before 9925" in note for note in result["meta"]["notes"])


def test_before_starts_below_that_post(capsys):
    site = Site(pages({"/s/telegram?before=441": "feed_before_441.html"}))
    _, result = run(["telegram", "read", "--before", "441", "--limit", "3", "--", "telegram"], capsys, site)
    assert urlsplit(site.urls[0]).query == "before=441"
    assert ids(result) == ["telegram/440", "telegram/439", "telegram/438"]


def test_the_earliest_page_ends_the_channel(capsys):
    site = Site(pages({"/s/telegram?before=2": "earliest.html"}))
    _, result = run(["telegram", "read", "--before", "2", "--", "telegram"], capsys, site)
    assert len(site.urls) == 1 and ids(result) == ["telegram/1"]
    assert result["items"][0]["text"] == "Channel created"


def test_post_forms_from_a_public_channel(capsys):
    _, result = run(["telegram", "read", "--limit", "8", "--", "sample_channel"], capsys,
                    Site(pages({"/s/sample_channel": "forms.html"})))
    by = {item["id"]: item for item in result["items"]}
    poll = by["sample_channel/33"]
    assert "Poll: Sample question?" in poll["text"] and "- Option A (20%)" in poll["text"]
    assert "- Option B (80%)" in poll["text"] and poll["raw"]["poll"]["voters"] == 835_000
    links = by["sample_channel/45"]["text"]
    assert "Sample text 1, line one.\nLine two with a link (https://example.com/page-1) and " \
           "https://example.org/long/path/1 🙂\nBold & done." in links
    assert by["sample_channel/53"]["text"] == "[photo]"
    assert by["sample_channel/55"]["text"].count("[photo]") == 2  # an album of two photos
    reply = by["sample_channel/61"]
    assert reply["raw"]["reply_to"] == "https://t.me/sample_channel/57"
    assert "Sample quoted text" not in reply["text"] and "[media" not in reply["text"]
    forwarded = by["sample_channel/63"]
    assert forwarded["raw"]["forwarded"] is True and "[video]" in forwarded["text"]
    assert forwarded["text"].startswith("[forwarded]\n")  # the preview hides this sender's name
    assert "forwarded_from" not in forwarded["raw"]
    assert by["sample_channel/67"]["text"] == "[file: Sample file]"
    assert by["sample_channel/74"]["text"] == HIDDEN  # a post Telegram opens only in its app
    assert by["sample_channel/74"]["engagement"]["views"] == 1_860_000


@pytest.mark.parametrize("value, number", [("1.2K", 1200), ("835K", 835_000), ("4.93M", 4_930_000), ("17", 17),
                                           ("1.5B", 1_500_000_000), ("", None), ("many", None)])
def test_views_become_numbers(value, number):
    assert telegram_read.views(value) == number


def test_a_missing_channel_or_turned_off_preview_is_not_found(capsys):
    site = Site(lambda url: (302, b""))
    code, result = run(["telegram", "read", "--", "nonexistentchannelzzq"], capsys, site)
    assert code == 1 and result["error"]["code"] == "not_found" and len(site.urls) == 1
    assert "preview" in result["error"]["message"]


def test_a_page_without_the_post_list_is_an_error_not_an_empty_success(capsys):
    site = Site(lambda url: (200, b"<!DOCTYPE html><html><body><div class='something_new'>Hi</div></body></html>"))
    code, result = run(["telegram", "read", "--", "telegram"], capsys, site)
    assert code == 1 and result["error"]["code"] == "upstream_error" and "layout" in result["error"]["message"]


@pytest.mark.parametrize("status, body, code_", [
    (429, b"", "rate_limited"), (403, b"<html>Forbidden</html>", "blocked"), (404, b"<html>Not found</html>", "not_found"),
    (502, b"<html>Bad gateway</html>", "upstream_error"),
])
def test_refusals_are_classified(status, body, code_, capsys):
    code, result = run(["telegram", "read", "--", "telegram"], capsys, Site(lambda url: (status, body)))
    assert code == 1 and result["error"]["code"] == code_


# --- one post ---------------------------------------------------------------------------------------------

def test_one_post_is_read_through_its_embed_page(capsys):
    site = Site(pages({"/telegram/460?embed=1": "embed_460.html"}))
    code, result = run(["telegram", "read", "--", "https://t.me/telegram/460"], capsys, site)
    assert code == 0 and len(site.urls) == 1 and ids(result) == ["telegram/460"]
    assert result["input"]["post"] == 460
    assert "https://telegram.org/blog/welcome-messages-buttons-TG-13" in result["items"][0]["text"]


def test_a_post_the_preview_does_not_have_is_not_found(capsys):
    site = Site(pages({"/telegram/99999?embed=1": "embed_missing.html"}))
    code, result = run(["telegram", "read", "--", "telegram/99999"], capsys, site)
    assert code == 1 and result["error"]["code"] == "not_found"


# --- search -----------------------------------------------------------------------------------------------

def test_search_sends_the_words_encoded_and_returns_newest_first(capsys):
    site = Site(lambda url: (200, html("search.html")))
    code, result = run(["telegram", "search", "--limit", "5", "--", "telegram", "сторис stories"], capsys, site)
    parts = urlsplit(site.urls[0])
    assert code == 0 and parts.netloc == "t.me" and parts.path == "/s/telegram"
    assert "%D1%81" in parts.query and parse_qs(parts.query)["q"] == ["сторис stories"]
    assert ids(result) == ["telegram/423", "telegram/420", "telegram/419", "telegram/416", "telegram/412"]
    assert result["action"] == "search"


def test_search_in_a_channel_of_another_name_stays_a_telegram_search(capsys):
    # The channel's name must not take the place of the source's name ("telegram") anywhere: in the reader's
    # envelope, or in the gate (its pause and channels_off checks, its rebuilt argument list).
    site = Site(lambda url: (200, html("search.html")))
    code, result = run(["telegram", "search", "--", "sample_channel", "stories"], capsys, site)
    assert result["channel"] == "telegram" and result["action"] == "search"
    assert urlsplit(site.urls[0]).path == "/s/sample_channel" and result["input"]["channel"] == "sample_channel"


def test_the_gate_runs_a_search_in_a_channel_of_another_name(tmp_path):
    reader = InProcess(lambda url: (200, html("search.html")))
    result, code = gate_run(["telegram", "search", "durov_russia", "stories"], tmp_path, reader)
    assert reader.calls == 1 and code == 0 and result["channel"] == "telegram"
    assert result["input"]["channel"] == "durov_russia"


def test_an_empty_search_is_nothing_found(capsys):
    code, result = run(["telegram", "search", "--", "telegram", "zzqqxxnothing"], capsys,
                       Site(lambda url: (200, html("search_none.html"))))
    assert code == 66 and result["ok"] and not result["items"]


# --- the production path ----------------------------------------------------------------------------------

@pytest.mark.parametrize("argv", [
    ["telegram", "read", "--", "telegram"],
    ["telegram", "read", "--", "https://t.me/telegram/460"],
    ["telegram", "search", "--", "telegram", "stories"],
])
def test_production_requests_go_once_to_t_me_with_our_agent_and_no_redirect(argv, monkeypatch, capsys):
    seen = []

    def fake(method, url, headers, body, *, limit=None):
        seen.append((url, dict(headers or {})))
        message = HTTPMessage()
        message["Location"] = "https://t.me/telegram"
        return 302, message, b""

    monkeypatch.setattr(http, "single_hop_response", fake)
    code = entry.main(argv, entry.Context(environ={}, sleep=lambda s: None))
    result = json.loads(capsys.readouterr().out)
    assert code == 1 and result["error"]["code"] == "not_found" and len(seen) == 1
    url, headers = seen[0]
    assert urlsplit(url).netloc == "t.me"
    assert [v for k, v in headers.items() if k.lower() == "user-agent"] == [x_helpers.USER_AGENT]


# --- through the gate -------------------------------------------------------------------------------------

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


def gate_run(argv, home, reader):
    return gate.run_action(argv, {"HERMES_HOME": str(home)}, reader=reader, clock=lambda: 1_800_000_000.0,
                           sleep=lambda s: None)


def test_a_missing_channel_pauses_nothing_and_the_next_read_goes_out(tmp_path):
    reader = InProcess(lambda url: (302, b""), pages({"/s/telegram": "feed.html"}))
    first, _ = gate_run(["telegram", "read", "nonexistentchannelzzq"], tmp_path, reader)
    second, code = gate_run(["telegram", "read", "telegram"], tmp_path, reader)
    assert first["error"]["code"] == "not_found" and reader.calls == 2 and code == 0 and second["ok"]


def test_a_rate_limit_pauses_telegram_only_and_sends_nothing_until_it_ends(tmp_path):
    reader = InProcess(lambda url: (429, b""))
    first, _ = gate_run(["telegram", "search", "telegram", "stories"], tmp_path, reader)
    assert first["error"]["code"] == "rate_limited"
    paused, code = gate_run(["telegram", "read", "telegram"], tmp_path, reader)
    assert reader.calls == 1 and code == 1 and paused["error"]["code"] == "rate_limited"
    assert paused["meta"]["sources"] == {"t.me-preview": {"status": "skipped", "ms": None,
                                                          "error_code": "rate_limited", "tries": 0}}
    state = json.loads((tmp_path / "cache" / gate.NAME / "state.json").read_text(encoding="utf-8"))
    assert set(state["stops"]) == {"telegram"}


def answering(result, code=66):
    def reader(argv, env, timeout):
        return code, (json.dumps(result) + "\n").encode()
    return reader


def empty(post):
    return {"ok": True, "channel": "telegram", "action": "read", "input": {"channel": "telegram", "post": post},
            "backend": "t.me-preview", "items": [], "meta": {"attempts": [], "notes": []}, "error": None}


def test_an_empty_answer_for_one_post_is_an_error_but_not_for_a_channel(tmp_path):
    result, code = gate_run(["telegram", "read", "https://t.me/telegram/460"], tmp_path, answering(empty(460)))
    assert not result["ok"] and code == 1
    result, code = gate_run(["telegram", "read", "telegram"], tmp_path, answering(empty(None)))
    assert result["ok"] and code == 66


@pytest.mark.parametrize("argv, flag", [
    (["telegram", "read", "telegram", "--q", "x"], "--q"),
    (["telegram", "search", "telegram", "x", "--before", "5"], "--before"),
    (["telegram", "read", "telegram", "--before", "x"], "--before"),
])
def test_flags_outside_the_table_are_refused_by_the_gate(argv, flag, tmp_path):
    result, code = gate_run(argv, tmp_path, InProcess())
    assert code == 2 and result["error"]["code"] == "usage" and flag in result["error"]["message"]


def test_the_gate_passes_limit_and_before(tmp_path):
    reader = InProcess(pages({"/s/telegram?before=441": "feed_before_441.html"}))
    result, code = gate_run(["telegram", "read", "telegram", "--limit", "2", "--before", "441"], tmp_path, reader)
    assert code == 0 and [i["id"] for i in result["items"]] == ["telegram/440", "telegram/439"]


def test_telegram_is_a_known_channel_for_channels_off(tmp_path):
    (tmp_path / f"{gate.NAME}.json").write_text(json.dumps({"channels_off": ["telegram"]}), encoding="utf-8")
    result, code = gate_run(["telegram", "read", "telegram"], tmp_path, InProcess())
    assert code == 2 and result["error"]["code"] == "config"
    assert not any("unknown channel" in n for n in result["meta"]["notes"])


# --- fixes after the code review of 1.1 ---------------------------------------------------------------------

def one_post(inner, post="sample_channel/5"):
    return (f'<section class="tgme_channel_history js-message_history"><div class="tgme_widget_message_wrap">'
            f'<div class="tgme_widget_message js-widget_message" data-post="{post}">{inner}'
            f'<div class="tgme_widget_message_footer"><span class="tgme_widget_message_views">1.2K</span>'
            f'<a class="tgme_widget_message_date" href="https://t.me/{post}"><time datetime="2026-01-01T00:00:00+00:00">'
            f'</time></a></div></div></div></section>')


def parse(markup):
    page = telegram_read.Page()
    page.feed(markup)
    page.close()
    return [telegram_read._item(p, "sample_channel") for p in page.posts]


def test_a_stray_closing_tag_does_not_cut_the_post():
    items = parse(one_post('<div class="tgme_widget_message_text js-message_text">one</span> two</div>'))
    assert items[0]["text"] == "one two" and items[0]["engagement"]["views"] == 1200
    assert items[0]["published_at"] == "2026-01-01T00:00:00Z"


def test_an_unclosed_link_keeps_its_text_and_address():
    # No other link after it in the post: nothing else may close it by accident.
    items = parse('<section class="tgme_channel_history"><div class="tgme_widget_message js-widget_message" '
                  'data-post="sample_channel/5"><div class="tgme_widget_message_text js-message_text">see '
                  '<a href="https://example.com/a">this</div><span class="tgme_widget_message_views">7</span>'
                  '</div></section>')
    assert items[0]["text"] == "see this (https://example.com/a)" and items[0]["engagement"]["views"] == 7


def test_a_link_opened_inside_another_keeps_both():
    items = parse(one_post('<div class="tgme_widget_message_text js-message_text"><a href="https://example.com/a">'
                           'first <a href="https://example.com/b">second</a> end</div>'))
    text = items[0]["text"]
    assert "first (https://example.com/a)" in text and "second (https://example.com/b)" in text


def test_a_post_left_open_is_kept_when_the_next_one_starts():
    markup = ('<section class="tgme_channel_history"><div class="tgme_widget_message js-widget_message" '
              'data-post="sample_channel/1"><div class="tgme_widget_message_text">first</div>'
              '<div class="tgme_widget_message js-widget_message" data-post="sample_channel/2">'
              '<div class="tgme_widget_message_text">second</div></div></section>')
    assert [i["id"] for i in parse(markup)] == ["sample_channel/1", "sample_channel/2"]


def test_every_file_of_a_group_is_named():
    doc = ('<a class="tgme_widget_message_document_wrap" href="#"><div class="tgme_widget_message_document">'
           '<div class="tgme_widget_message_document_title">{}</div></div></a>')
    items = parse(one_post(doc.format("one.pdf") + doc.format("two.mp3")))
    assert "[file: one.pdf]" in items[0]["text"] and "[file: two.mp3]" in items[0]["text"]


def test_a_blank_card_title_falls_back_to_the_site_name():
    card = ('<a class="tgme_widget_message_link_preview" href="https://example.com/x">'
            '<div class="link_preview_site_name">Example</div><div class="link_preview_title">  </div></a>')
    assert "[link card] Example: https://example.com/x" in parse(one_post(card))[0]["text"]


def test_an_absurd_view_count_is_no_number():
    assert telegram_read.views("9" * 400) is None


@pytest.mark.parametrize("value", ["https://t.me/S/telegram", "t.me/S/telegram/460"])
def test_the_preview_path_in_capitals_is_read(value):
    assert telegram_read.parse_target(value)[0] == "telegram"


def test_four_letter_names_are_channels():
    assert telegram_read.parse_target("@abcd") == ("abcd", None)


def test_a_search_that_runs_out_of_pages_does_not_offer_before(capsys):
    _, result = run(["telegram", "search", "--limit", "100", "--", "telegram", "x"], capsys, Site(endless))
    assert len(result["items"]) == 75 and not any("--before" in n for n in result["meta"]["notes"])
    assert any("5 pages" in n for n in result["meta"]["notes"])


def ends_on_page_five(url):
    status, body = endless(url)
    if "before=9940" in url:  # the fifth page holds the channel's first post: no older page
        body = body.replace(b'data-before="9925"', b"")
    return status, body


def test_a_channel_that_ends_on_the_fifth_page_gets_no_hint_for_older_posts(capsys):
    _, result = run(["telegram", "read", "--limit", "100", "--", "telegram"], capsys, Site(ends_on_page_five))
    assert len(result["items"]) == 75 and not any("--before" in n for n in result["meta"]["notes"])


def test_a_page_pointing_to_itself_or_newer_stops_the_reading(capsys):
    def answer(url):
        return 200, html("feed.html").replace(b'data-before="441"', b'data-before="500"')
    site = Site(answer)
    _, result = run(["telegram", "read", "--limit", "50", "--", "telegram"], capsys, site)
    assert len(site.urls) == 1 and len(result["items"]) == 20


@pytest.mark.parametrize("status, code_", [(400, "upstream_error"), (414, "upstream_error"), (451, "upstream_error"),
                                           (401, "auth_failed"), (403, "blocked")])
def test_an_error_page_pauses_only_when_telegram_refuses_us(status, code_, capsys):
    code, result = run(["telegram", "search", "--", "telegram", "x" * 50], capsys,
                       Site(lambda url: (status, b"<html><body>Error</body></html>")))
    assert result["error"]["code"] == code_


# --- posts the web preview does not show (1.3.2) --------------------------------------------------------------

POST = "https://t.me/sample_channel/254"
EMBED, PAGE = "/sample_channel/254?embed=1", "/sample_channel/254"


class Recorded:
    """An answer by URL for `InProcess`, which records the URLs."""

    def __init__(self, answer):
        self.answer, self.urls = answer, []

    def __call__(self, url):
        self.urls.append(url)
        return self.answer(url)


def test_a_hidden_post_gives_the_text_of_its_link_preview_and_says_so(tmp_path):
    site = Recorded(pages({EMBED: "embed_hidden.html", PAGE: "post_hidden.html"}))
    result, code = gate_run(["telegram", "read", POST], tmp_path, InProcess(site))
    assert [urlsplit(u).netloc for u in site.urls] == ["t.me", "t.me"]
    assert [urlsplit(u).path for u in site.urls] == [PAGE, PAGE] and "embed" not in site.urls[1]
    assert code == 0 and result["ok"] and result["meta"]["partial"] is True
    (post,) = result["items"]
    marker, text = post["text"].split("\n\n", 1)
    assert marker == FROM_PREVIEW
    assert text.startswith("Sample title of a rich post\n\nFirst sample paragraph with a hidden mark")  # U+200B is gone
    assert text.endswith("\nThe last sample line stops in the mid\u2026")
    assert post["engagement"]["views"] == 281 and post["published_at"].endswith("Z") and "media" not in post["raw"]
    assert any("link preview" in n and "whole post" in n for n in result["meta"]["notes"])


@pytest.mark.parametrize("second", [
    lambda: (200, html("post_missing.html")),  # no such post for t.me: the description is the channel's
    lambda: (200, html("post_hidden.html").replace(b'data-telegram-post="sample_channel/254"',
                                                   b'data-telegram-post="sample_channel/255"')),
    lambda: (200, html("post_hidden.html").replace(b"og:description", b"og:other")),
    lambda: (302, b""),
    lambda: (404, b""),
])
def test_without_a_link_preview_the_post_is_marked_as_not_shown(second, tmp_path):
    site = Recorded(lambda url: (200, html("embed_hidden.html")) if "embed=1" in url else second())
    result, code = gate_run(["telegram", "read", POST], tmp_path, InProcess(site))
    assert len(site.urls) == 2 and code == 0 and result["ok"] and result["error"] is None
    assert result["items"][0]["text"] == HIDDEN and result["meta"]["partial"] is True
    assert any("was not read" in n for n in result["meta"]["notes"])
    assert BIO not in json.dumps(result) and "Sample title" not in json.dumps(result)


def test_an_empty_link_preview_is_no_text(capsys):
    before, rest = html("post_hidden.html").decode().split('property="og:description" content="', 1)
    page = f'{before}property="og:description" content="{rest[rest.index(chr(34)):]}'.encode()
    site = Site(lambda url: (200, html("embed_hidden.html") if "embed=1" in url else page))
    _, result = run(["telegram", "read", "--", POST], capsys, site)
    assert result["items"][0]["text"] == HIDDEN and result["error"] is None


@pytest.mark.parametrize("status, error, paused", [(429, "rate_limited", True), (403, "blocked", True),
                                                   (500, "upstream_error", False)])
def test_a_refused_link_preview_keeps_the_post_and_reports_the_failure(status, error, paused, tmp_path):
    reader = InProcess(lambda url: (200, html("embed_hidden.html")) if "embed=1" in url else (status, b""),
                       pages({"/s/telegram": "feed.html"}))
    result, code = gate_run(["telegram", "read", POST], tmp_path, reader)
    assert code == 1 and result["error"]["code"] == error and result["meta"]["partial"] is True
    assert [i["text"] for i in result["items"]] == [HIDDEN]
    following, _ = gate_run(["telegram", "read", "telegram"], tmp_path, reader)
    assert reader.calls == (1 if paused else 2) and following["ok"] is not paused


@pytest.mark.parametrize("argv", [["telegram", "read", "sample_channel", "--limit", "5"],
                                  ["telegram", "search", "sample_channel", "sample", "--limit", "5"]])
def test_a_list_names_the_posts_it_could_not_read_and_fetches_nothing_more(argv, tmp_path):
    site = Recorded(lambda url: (200, html("feed_hidden.html")))
    result, code = gate_run(argv, tmp_path, InProcess(site))
    assert len(site.urls) == 1 and code == 0 and result["meta"]["partial"] is True
    by = {i["id"].split("/")[1]: i["text"] for i in result["items"]}
    assert [n for n, text in by.items() if text == HIDDEN] == ["256", "254", "253"]
    assert by["249"] == "[photo]\n\nSample text of post 249." and by["246"] == "[photo]\n\nSample text of post 246."
    (note,) = [n for n in result["meta"]["notes"] if "not read" in n]
    assert "3 of 5 posts" in note and "256, 254, 253" in note and "249" not in note
    assert BIO not in json.dumps(result)


def test_a_forwarded_hidden_post_is_still_not_shown():
    (item,) = parse(one_post('<div class="tgme_widget_message_forwarded_from">Forwarded from <a class='
                             '"tgme_widget_message_forwarded_from_name" href="https://t.me/other"><span>Other'
                             '</span></a></div>' + UNSUPPORTED))
    assert item["text"] == f"[forwarded from Other]\n\n{HIDDEN}"


def test_the_warning_survives_brief_fields_and_a_saved_answer(tmp_path):
    def read(*flags, home="a", settings=None):
        (tmp_path / home).mkdir(exist_ok=True)
        if settings:
            (tmp_path / home / f"{gate.NAME}.json").write_text(json.dumps(settings), encoding="utf-8")
        site = Recorded(pages({EMBED: "embed_hidden.html", PAGE: "post_hidden.html"}))
        return gate_run(["telegram", "read", POST, *flags], tmp_path / home, InProcess(site))[0]

    brief = read("--brief")
    assert brief["items"][0]["text"].startswith(FROM_PREVIEW[:60]) and brief["meta"]["partial"] is True
    for result in (read("--fields", "id,url"), read(home="b", settings={"inline_limit_bytes": 1000})):
        assert result["meta"]["partial"] is True
        assert any("link preview" in n for n in result["meta"]["notes"])
    assert result["meta"]["output_file"] and result["items"] == []


# Guards: these hold before the fix too, and break when the fix takes too many posts for hidden ones.

UNSUPPORTED = ('<div class="message_media_not_supported_wrap"><div class="message_media_not_supported"><div class='
               '"message_media_not_supported_label">Please open Telegram to view this post</div></div></div>')


@pytest.mark.parametrize("inner, text", [
    ('<div class="media_supported_cont"><a class="tgme_widget_message_photo_wrap"></a><div class='
     '"tgme_widget_message_text js-message_text">words</div></div><div class="media_not_supported_cont">'
     + UNSUPPORTED + "</div>", "[photo]\n\nwords"),
    ('<a class="tgme_widget_message_video_player">' + UNSUPPORTED + "</a>", "[video]"),
    ('<div class="tgme_widget_message_document_wrap"><div class="tgme_widget_message_document_title">a.pdf</div>'
     "</div>", "[file: a.pdf]"),
    ('<div class="tgme_widget_message_poll"><div class="tgme_widget_message_poll_question">Q?</div></div>', "Poll: Q?"),
    (UNSUPPORTED + '<div class="tgme_widget_message_text js-message_text">words</div>',
     "[media the web preview does not show]\n\nwords"),
    (UNSUPPORTED + '<div class="tgme_widget_message_poll"><div class="tgme_widget_message_poll_question">Q?</div></div>',
     "[media the web preview does not show]\n\nPoll: Q?"),
])
def test_posts_with_something_shown_are_read_in_one_request_and_whole(inner, text, tmp_path):
    site = Recorded(lambda url: (200, one_post(inner, "sample_channel/254").encode()))
    result, code = gate_run(["telegram", "read", POST], tmp_path, InProcess(site))
    assert len(site.urls) == 1 and code == 0 and result["items"][0]["text"] == text
    assert result["meta"]["partial"] is False and not any("not read" in n or "link preview" in n
                                                          for n in result["meta"]["notes"])
