"""`bluesky read` and `bluesky feed`, end to end in the reader process and through the gate, with only the
network replaced.

Requirements, in the user's terms:
- `bluesky read` takes a post link as people paste it (`https://bsky.app/profile/<handle or DID>/post/<id>`) or
  an `at://<handle or DID>/app.bsky.feed.post/<id>` address. Another host, another record type, extra path
  segments or garbage are a usage error before any request.
- `bluesky feed` takes `handle`, `@handle`, a DID or a profile link; anything else is a usage error without a
  request. `--replies` is 0-100 and `--limit` 1-100; outside that, a usage error without a request.
- Requests go to public.api.bsky.app only, with this plugin's User-Agent, never following a redirect: one for
  `read`; for `feed`, pages of at least 30 posts by the cursor until `--limit` posts, at most 3 requests.
- `read` returns the post first, then its replies in the server's order, each followed by its own replies
  (`raw.depth`, `raw.parent_id`); `--replies` cuts on our side and says how many of how many; `--replies 0`
  asks for no replies at all. Items carry no nested thread (an item stays small).
- A post that is itself a reply says which post it answers (`raw.reply_to`), without fetching it.
- Links are full in the text (a link the app shortened to "example.com/abc..." is replaced by its address);
  images, videos, link cards and quoted posts are described briefly in the text; nothing is downloaded.
- A post or author labelled `!no-unauthenticated` ("do not show me to people who are not signed in") is not
  shown: a requested post is refused, a reply or a feed post is skipped and counted, a quote is hidden.
- Replies that are deleted or blocked are skipped and counted; the post and the other replies stay.
- A missing or blocked post is `not_found` and pauses nothing: the next read still goes out. A rate limit
  (429) is `rate_limited`, not retried, and pauses Bluesky only, with no request until the pause ends.
  A service refusal (403 page) is `blocked`. Bluesky saying our own request is malformed is an
  `upstream_error`, not a missing post.
- `feed` marks reposts (`raw.repost_by`, `author` = who wrote the text) and the pinned post (`raw.pinned`), and
  returns at most `--limit` posts even when the server adds the pin on top. An empty feed is exit 66, not an
  error; an empty `read` is an error.
- In `read`, replies are cut at the comment length, the post at the post length.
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
from socialreader import bluesky_read, entry, gate

FIXTURES = Path(__file__).parent / "fixtures" / "bluesky"
API_HOST = "public.api.bsky.app"
OFFICIAL = "did:plc:z72i7hdynmk6r22z27h6tvur"
ROOT = "3n4sllz2yc22e"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def no_sleep(seconds):
    pytest.fail(f"the read slept {seconds} s")


def refuse_network(*args, **kwargs):
    pytest.fail("a request was made")


class Api:
    """A fake `ctx.transport` that answers every request with one (status, body) and records the URLs."""

    def __init__(self, status, body):
        self.status, self.body, self.urls = status, body, []

    def __call__(self, method, url, headers, body):
        self.urls.append(url)
        data = self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()
        return self.status, data

    def query(self, n=0):
        parts = urlsplit(self.urls[n])
        return parts.netloc, parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}


def run(argv, capsys, transport):
    code = entry.main(argv, entry.Context(environ={}, transport=transport, sleep=no_sleep))
    return code, json.loads(capsys.readouterr().out)


def ids(result):
    return [item["id"].rsplit("/", 1)[1] for item in result["items"]]


# --- input ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("https://bsky.app/profile/bsky.app/post/3n4sllz2yc22e", ("bsky.app", ROOT)),
    ("https://bsky.app/profile/BSKY.app/post/3n4sllz2yc22e/", ("bsky.app", ROOT)),
    ("https://bsky.app/profile/bsky.app/post/3n4sllz2yc22e?ref=share", ("bsky.app", ROOT)),
    (f"https://bsky.app/profile/{OFFICIAL}/post/3n4sllz2yc22e", (OFFICIAL, ROOT)),
    ("at://bsky.app/app.bsky.feed.post/3n4sllz2yc22e", ("bsky.app", ROOT)),
    (f"at://{OFFICIAL}/app.bsky.feed.post/3n4sllz2yc22e", (OFFICIAL, ROOT)),
    ("  https://bsky.app/profile/someone.example.com/post/3abc  ", ("someone.example.com", "3abc")),
    ("bsky.app/profile/bsky.app/post/3n4sllz2yc22e", ("bsky.app", ROOT)),  # without https://
])
def test_post_links_people_paste_are_read(value, expected):
    assert bluesky_read.parse_post(value) == expected


@pytest.mark.parametrize("value", [
    "", "3n4sllz2yc22e", "not a link",
    "https://staging.bsky.app/profile/bsky.app/post/3n4sllz2yc22e",
    "https://example.com/profile/bsky.app/post/3n4sllz2yc22e",
    "example.com/profile/bsky.app/post/3n4sllz2yc22e", "staging.bsky.app/profile/bsky.app/post/3n4sllz2yc22e",
    "example.com/bsky.app/profile/bsky.app/post/3n4sllz2yc22e",
    "https://bsky.app.example.com/profile/bsky.app/post/3n4sllz2yc22e",
    "https://bsky.app/profile/bsky.app/post/3n4sllz2yc22e/extra",
    "https://bsky.app/profile/bsky.app/post/",
    "https://bsky.app/profile/bsky.app",
    "https://bsky.app/profile/bsky.app/lists/3abc",
    "at://bsky.app/app.bsky.feed.like/3n4sllz2yc22e",
    "at://bsky.app/app.bsky.feed.post/3n4sllz2yc22e/extra",
    "at://bsky.app/app.bsky.feed.post/",
    "at://not a handle/app.bsky.feed.post/3abc",
    "https://bsky.app/profile/not_a_handle/post/3abc",
])
def test_anything_else_is_not_a_post(value):
    assert bluesky_read.parse_post(value) is None


@pytest.mark.parametrize("value, expected", [
    ("bsky.app", "bsky.app"), ("@bsky.app", "bsky.app"), ("Someone.Example.com", "someone.example.com"),
    (OFFICIAL, OFFICIAL), ("https://bsky.app/profile/bsky.app", "bsky.app"),
    ("bsky.app/profile/someone.example.com", "someone.example.com"),
    ("https://bsky.app/profile/bsky.app/", "bsky.app"), (f"https://bsky.app/profile/{OFFICIAL}", OFFICIAL),
])
def test_authors_people_name_are_read(value, expected):
    assert bluesky_read.parse_actor(value) == expected


@pytest.mark.parametrize("value", [
    "", "bsky", "@", "not a handle", "https://bsky.app/profile/bsky.app/post/3abc",
    "https://example.com/profile/bsky.app", "did:plc:short", "at://bsky.app",
])
def test_anything_else_is_not_an_author(value):
    assert bluesky_read.parse_actor(value) is None


@pytest.mark.parametrize("argv", [
    ["bluesky", "read", "https://example.com/profile/bsky.app/post/3abc"],
    ["bluesky", "read", "at://bsky.app/app.bsky.feed.like/3abc"],
    ["bluesky", "read", "--replies", "-1", "--", "at://bsky.app/app.bsky.feed.post/3abc"],
    ["bluesky", "read", "--replies", "101", "--", "at://bsky.app/app.bsky.feed.post/3abc"],
    ["bluesky", "feed", "not a handle"],
    ["bluesky", "feed", "--limit", "0", "--", "bsky.app"],
    ["bluesky", "feed", "--limit", "101", "--", "bsky.app"],
])
def test_bad_input_is_a_usage_error_without_a_request(argv, capsys):
    code, result = run(argv, capsys, refuse_network)
    assert code == 2 and result["error"]["code"] == "usage"


@pytest.mark.parametrize("count", ["0", "100"])
def test_replies_0_and_100_are_accepted(count, capsys):
    api = Api(200, fixture("thread.json"))
    code, result = run(["bluesky", "read", "--replies", count, "--", f"at://bsky.app/app.bsky.feed.post/{ROOT}"],
                       capsys, api)
    assert code == 0 and result["ok"]


# --- read -------------------------------------------------------------------------------------------------

def read_thread(capsys, *extra, body=None):
    api = Api(200, body if body is not None else fixture("thread.json"))
    code, result = run(["bluesky", "read", *extra, "--", f"https://bsky.app/profile/bsky.app/post/{ROOT}"],
                       capsys, api)
    return code, result, api


def test_read_asks_the_public_appview_once_for_the_thread_without_parents(capsys):
    code, result, api = read_thread(capsys)
    assert code == 0 and len(api.urls) == 1
    host, path, params = api.query()
    assert host == API_HOST and path == "/xrpc/app.bsky.feed.getPostThread"
    assert params == {"uri": f"at://bsky.app/app.bsky.feed.post/{ROOT}", "depth": "3", "parentHeight": "0"}
    assert result["backend"] == "bluesky-appview"


def test_read_returns_the_post_first_then_replies_parents_before_their_replies(capsys):
    _, result, _ = read_thread(capsys)
    post, *replies = result["items"]
    assert post["id"] == f"at://{OFFICIAL}/app.bsky.feed.post/{ROOT}"
    assert post["url"] == f"https://bsky.app/profile/bsky.app/post/{ROOT}"
    assert post["author"] == "bsky.app" and post["published_at"] == "2026-12-16T18:24:50.079Z"
    assert post["engagement"]["replies"] == 509 and post["engagement"]["likes"] > 0
    assert post["source"] == "bluesky" and post["raw"]["kind"] == "post"
    # 3n4snjznhd22n and 3n4smtmv3hc2n are hidden (!no-unauthenticated); the replies under the second stay
    assert ids(result)[1:] == ["3n4v2w6uhgk2r", "3n4va3unvjc2r", "3n4va3utn4c2r", "3n4vx4k2bxc27",
                               "3n4soh6pzwk2p", "3n4ssefmyak2f", "3n4unlu4phk2g"]
    depth = {r["id"].rsplit("/", 1)[1]: (r["raw"]["depth"], r["raw"]["parent_id"].rsplit("/", 1)[1])
             for r in replies}
    assert depth["3n4v2w6uhgk2r"] == (1, ROOT)
    assert depth["3n4va3unvjc2r"] == (2, "3n4v2w6uhgk2r")
    assert depth["3n4va3utn4c2r"] == (3, "3n4va3unvjc2r")
    assert depth["3n4soh6pzwk2p"] == (2, "3n4smtmv3hc2n")
    assert depth["3n4unlu4phk2g"] == (3, "3n4ssefmyak2f")
    assert all(r["raw"]["kind"] == "reply" for r in replies)


def test_depth_and_parent_survive_brief(capsys):
    _, result, _ = read_thread(capsys, "--brief")
    reply = result["items"][1]
    assert reply["raw"]["depth"] == 1 and reply["raw"]["parent_id"].endswith(ROOT)


def test_deleted_blocked_and_hidden_replies_are_skipped_and_counted(capsys):
    _, result, _ = read_thread(capsys)
    notes = " ".join(result["meta"]["notes"])
    assert "3n4zzzzzzzzz2" not in json.dumps(result["items"])  # the reply whose author hides from logged-out readers
    assert "2 replies" in notes and "deleted or blocked" in notes
    assert "3 replies" in notes and "!no-unauthenticated" in notes
    for hidden in ("3n4snjznhd22n", "3n4smtmv3hc2n"):
        assert hidden not in " ".join(item["id"] for item in result["items"])
    assert len(result["items"]) == 8


def test_replies_are_cut_on_our_side_with_a_count(capsys):
    _, result, api = read_thread(capsys, "--replies", "3")
    assert ids(result) == [ROOT, "3n4v2w6uhgk2r", "3n4va3unvjc2r", "3n4va3utn4c2r"]
    assert any("3 of 7" in note for note in result["meta"]["notes"])
    assert api.query()[2]["depth"] == "3"


def test_no_replies_asked_means_depth_zero_and_only_the_post(capsys):
    _, result, api = read_thread(capsys, "--replies", "0")
    assert api.query()[2]["depth"] == "0"
    assert ids(result) == [ROOT]


def test_items_carry_no_nested_thread(capsys):
    _, result, _ = read_thread(capsys)
    for item in result["items"]:
        raw = json.dumps(item["raw"])
        assert '"replies"' not in raw and '"parent"' not in raw and '"thread"' not in raw
        assert len(json.dumps(item)) < 4000


def test_a_post_that_is_a_reply_names_the_post_it_answers(capsys):
    api = Api(200, fixture("thread_reply.json"))
    _, result = run(["bluesky", "read", "--", "at://bsky.app/app.bsky.feed.post/3n4va3utp2s2r"], capsys, api)
    post = result["items"][0]
    assert post["raw"]["reply_to"] == "https://bsky.app/profile/did:plc:z72i7hdynmk6r22z27h6tvur/post/3n4va3utn4c2r"
    assert any("reply to" in note and "3n4va3utn4c2r" in note for note in result["meta"]["notes"])


ROOT_URI = f"at://{OFFICIAL}/app.bsky.feed.post/{ROOT}"


@pytest.mark.parametrize("thread, words", [
    ({"$type": "app.bsky.feed.defs#notFoundPost", "uri": ROOT_URI, "notFound": True}, "not found"),
    ({"$type": "app.bsky.feed.defs#blockedPost", "uri": ROOT_URI, "blocked": True, "author": {"did": OFFICIAL}},
     "blocked"),
])
def test_a_missing_or_blocked_post_is_not_found(thread, words, capsys):
    code, result, _ = read_thread(capsys, body={"thread": thread})
    assert code == 1 and result["error"]["code"] == "not_found" and words in result["error"]["message"]


def test_a_post_whose_author_hides_from_logged_out_readers_is_refused(capsys):
    data = fixture("thread.json")
    labelled = data["thread"]["replies"][-1]["post"]
    code, result, _ = read_thread(capsys, body={"thread": {"$type": "app.bsky.feed.defs#threadViewPost",
                                                           "post": labelled, "replies": []}})
    assert code == 1 and result["error"]["code"] == "not_found"
    assert "not signed in" in result["error"]["message"] and not result["items"]


def test_a_post_labelled_itself_is_refused_too(capsys):
    data = fixture("thread.json")
    post = data["thread"]["post"]
    post["labels"] = [{"src": OFFICIAL, "uri": post["uri"], "val": "!no-unauthenticated", "cts": "2026-12-16T18:24:50Z"}]
    code, result, _ = read_thread(capsys, body={"thread": {"$type": "app.bsky.feed.defs#threadViewPost",
                                                           "post": post, "replies": []}})
    assert result["error"]["code"] == "not_found" and not result["items"]


@pytest.mark.parametrize("status, body, code_", [
    (400, {"error": "NotFound", "message": "Post not found: at://x/app.bsky.feed.post/3abc"}, "not_found"),
    (400, {"error": "InvalidRequest", "message": "Profile not found"}, "not_found"),
    (400, {"error": "AccountTakedown", "message": "Account has been suspended"}, "not_found"),
    (400, {"error": "InvalidRequest", "message": "Invalid app.bsky.feed.getPostThread params: Invalid at-uri"},
     "upstream_error"),
    (403, b"<html><head><title>403 Forbidden</title></head></html>", "blocked"),
    (500, b"<html>Internal error</html>", "upstream_error"),
    (302, b"", "upstream_error"),
    (200, b"{not json", "upstream_error"),
    (200, "deep", "upstream_error"),  # nested past the JSON decoder's recursion limit
    (200, {"no": "thread"}, "upstream_error"),
])
def test_errors_are_classified(status, body, code_, capsys):
    api = Api(status, b"[" * 100000 + b"]" * 100000 if body == "deep" else body)
    code, result = run(["bluesky", "read", "--", f"at://bsky.app/app.bsky.feed.post/{ROOT}"], capsys, api)
    assert code == 1 and result["error"]["code"] == code_ and len(api.urls) == 1
    assert result["meta"]["attempts"][0]["backend"] == "bluesky-appview"


def test_a_short_link_in_the_text_is_replaced_by_its_full_address(capsys):
    _, result = feed(capsys)
    video = item(result, "3n2opitxdyc2j")
    assert "https://bsky.app/settings/beta-features" in video["text"] and "bet..." not in video["text"]
    card = item(result, "3n4nsllwo622v")
    assert "obsessed with https://atmochi.pet, a little friend" in card["text"]  # in the text, not the card


def test_embeds_are_described_in_the_text(capsys):
    _, result = feed(capsys)
    with_media = item(result, "3n4xmoj7k2c26")
    assert "[image: A pink, purple, and blue sunset" in with_media["text"]
    assert "[quoted post hidden" in with_media["text"]
    assert "Sample text" not in with_media["text"]  # the hidden quote's own text
    quote = item(result, "3n4uxvt5rns2s")
    assert "[quote]" in quote["text"] and quote["raw"]["quoted"]["author"]
    assert "[video" in video_text(result)
    assert "[link card]" in item(result, "3n4nsllwo622v")["text"]


def video_text(result):
    return item(result, "3n2opitxdyc2j")["text"]


# --- feed -------------------------------------------------------------------------------------------------

def feed(capsys, *extra, body=None, author="bsky.app"):
    api = Api(200, body if body is not None else fixture("feed.json"))
    code, result = run(["bluesky", "feed", *extra, "--", author], capsys, api)
    result["_api"] = api
    return code, result


def item(result, rkey):
    return next(i for i in result["items"] if i["id"].endswith("/" + rkey))


def test_feed_asks_for_the_authors_posts_and_threads_with_the_pin(capsys):
    code, result = feed(capsys, "--limit", "30", author="@bsky.app")
    host, path, params = result["_api"].query()
    assert code == 0 and host == API_HOST and path == "/xrpc/app.bsky.feed.getAuthorFeed"
    assert params == {"actor": "bsky.app", "filter": "posts_and_author_threads", "includePins": "true",
                      "limit": "30"}


def test_feed_marks_the_pin_and_reposts(capsys):
    _, result = feed(capsys)
    assert item(result, "3l6oveex3ii2l")["raw"]["pinned"] is True
    repost = item(result, "3n4swkrfzrs2x")
    assert repost["raw"]["repost_by"] == "bsky.app" and repost["author"] == "user3.example.com"
    assert "pinned" not in item(result, "3n4nsllwo622v")["raw"]


def test_feed_skips_and_counts_posts_of_authors_hiding_from_logged_out_readers(capsys):
    _, result = feed(capsys)
    assert not any(i["id"].endswith("3n3mvo764cs2u") for i in result["items"])
    assert len(result["items"]) == 8
    assert any("1 post" in n and "!no-unauthenticated" in n for n in result["meta"]["notes"])


def test_feed_returns_at_most_the_limit(capsys):
    _, result = feed(capsys, "--limit", "3")
    assert ids(result) == ["3l6oveex3ii2l", "3n4xmoj7k2c26", "3n4va3utp2s2r"]


def test_a_reply_in_the_feed_names_its_parent(capsys):
    _, result = feed(capsys)
    assert item(result, "3n4va3utp2s2r")["raw"]["reply_to"].endswith("/post/3n4va3utn4c2r")


def test_an_empty_feed_is_nothing_found_not_an_error(capsys):
    code, result = feed(capsys, body={"feed": []})
    assert code == 66 and result["ok"] and result["error"] is None


def test_an_unknown_author_is_not_found(capsys):
    api = Api(400, {"error": "InvalidRequest", "message": "Profile not found"})
    code, result = run(["bluesky", "feed", "--", "nobody.example.com"], capsys, api)
    assert code == 1 and result["error"]["code"] == "not_found"


def test_a_feed_of_an_author_who_hides_from_logged_out_readers_is_refused(capsys):
    data = fixture("feed.json")
    hidden = next(f for f in data["feed"] if f["post"]["uri"].endswith("3n3mvo764cs2u"))
    author = hidden["post"]["author"]["handle"]
    own = {"post": hidden["post"]}
    code, result = feed(capsys, body={"feed": [own]}, author=author)
    assert code == 1 and result["error"]["code"] == "not_found" and "not signed in" in result["error"]["message"]


# --- the production path: own User-Agent, one hop ---------------------------------------------------------

def serve(monkeypatch, status, body, headers=None):
    seen = []

    def fake(method, url, request_headers, request_body, *, limit=None):
        seen.append((url, dict(request_headers or {})))
        message = HTTPMessage()
        for key, value in (headers or {}).items():
            message[key] = value
        return status, message, body

    monkeypatch.setattr(http, "single_hop_response", fake)
    return seen


@pytest.mark.parametrize("argv", [
    ["bluesky", "read", "--", f"at://bsky.app/app.bsky.feed.post/{ROOT}"],
    ["bluesky", "feed", "--", "bsky.app"],
])
def test_production_requests_go_once_to_the_appview_with_our_agent_and_no_redirect(argv, monkeypatch, capsys):
    seen = serve(monkeypatch, 302, b"", {"Location": "https://elsewhere.example.com/"})
    code = entry.main(argv, entry.Context(environ={}, sleep=no_sleep))
    result = json.loads(capsys.readouterr().out)
    assert code == 1 and not result["ok"] and len(seen) == 1
    url, headers = seen[0]
    assert urlsplit(url).netloc == API_HOST
    assert [v for k, v in headers.items() if k.lower() == "user-agent"] == [x_helpers.USER_AGENT]


def test_a_429_is_rate_limited_with_its_reset_and_no_retry(monkeypatch, capsys):
    seen = serve(monkeypatch, 429, b'{"error":"RateLimitExceeded","message":"Rate Limit Exceeded"}',
                 {"RateLimit-Reset": "1800000300", "Content-Type": "application/json"})
    code = entry.main(["bluesky", "read", "--", f"at://bsky.app/app.bsky.feed.post/{ROOT}"],
                      entry.Context(environ={}, sleep=no_sleep))
    result = json.loads(capsys.readouterr().out)
    assert code == 1 and result["error"]["code"] == "rate_limited" and len(seen) == 1
    assert "2027-01-15T08:05:00Z" in result["error"]["message"]


# --- through the gate -------------------------------------------------------------------------------------

class InProcess:
    """The gate's reader, run in this process against a fake transport (the gate's own code runs unchanged)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    def __call__(self, argv, env, timeout):
        self.calls += 1
        api = Api(*self.answers.pop(0))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = entry.main(argv, entry.Context(environ={}, transport=api, sleep=no_sleep))
        return code, out.getvalue().encode()


def gate_run(argv, home, reader, now=1_800_000_000.0):
    return gate.run_action(argv, {"HERMES_HOME": str(home)}, reader=reader, clock=lambda: now, sleep=no_sleep)


BLOCKED_ROOT = {"thread": {"$type": "app.bsky.feed.defs#blockedPost", "uri": ROOT_URI, "blocked": True,
                           "author": {"did": OFFICIAL}}}


def test_a_blocked_post_pauses_nothing_and_the_next_read_goes_out(tmp_path):
    reader = InProcess((200, BLOCKED_ROOT), (200, fixture("thread.json")))
    first, _ = gate_run(["bluesky", "read", f"at://bsky.app/app.bsky.feed.post/{ROOT}"], tmp_path, reader)
    second, code = gate_run(["bluesky", "read", f"at://bsky.app/app.bsky.feed.post/{ROOT}"], tmp_path, reader)
    assert first["error"]["code"] == "not_found"
    assert reader.calls == 2 and code == 0 and second["ok"]


def test_a_rate_limit_pauses_bluesky_only_and_sends_nothing_until_it_ends(tmp_path):
    reader = InProcess((429, b'{"error":"RateLimitExceeded"}'))
    first, _ = gate_run(["bluesky", "feed", "bsky.app"], tmp_path, reader)
    assert first["error"]["code"] == "rate_limited"
    paused, code = gate_run(["bluesky", "read", f"at://bsky.app/app.bsky.feed.post/{ROOT}"], tmp_path, reader)
    assert reader.calls == 1 and code == 1 and paused["error"]["code"] == "rate_limited"
    assert paused["meta"]["sources"] == {"bluesky-appview": {"status": "skipped", "ms": None,
                                                             "error_code": "rate_limited", "tries": 0}}
    state = json.loads((tmp_path / "cache" / gate.NAME / "state.json").read_text(encoding="utf-8"))
    assert set(state["stops"]) == {"bluesky"}


def test_a_service_refusal_pauses_bluesky(tmp_path):
    reader = InProcess((403, b"<html><title>403 Forbidden</title></html>"))
    result, _ = gate_run(["bluesky", "read", f"at://bsky.app/app.bsky.feed.post/{ROOT}"], tmp_path, reader)
    assert result["error"]["code"] == "blocked"
    state = json.loads((tmp_path / "cache" / gate.NAME / "state.json").read_text(encoding="utf-8"))
    assert state["stops"]["bluesky"]["code"] == "blocked"


def test_an_empty_read_is_an_error_but_an_empty_feed_is_not(tmp_path):
    # A reader that answered `ok` with no post (a broken answer the adapter missed): the gate must not pass it on.
    reader = gate_reader_answering({"ok": True, "channel": "bluesky", "action": "read", "input": {}, "backend": "b",
                                    "items": [], "meta": {"attempts": [], "notes": []}, "error": None}, 66)
    result, code = gate_run(["bluesky", "read", f"at://bsky.app/app.bsky.feed.post/{ROOT}"], tmp_path, reader)
    assert not result["ok"] and code == 1
    reader = InProcess((200, {"feed": []}))
    result, code = gate_run(["bluesky", "feed", "bsky.app"], tmp_path, reader)
    assert result["ok"] and code == 66


def gate_reader_answering(result, code):
    def reader(argv, env, timeout):
        return code, (json.dumps(result) + "\n").encode()
    return reader


def test_in_a_read_replies_are_cut_as_comments_and_the_post_as_a_post(tmp_path):
    data = fixture("thread.json")
    data["thread"]["post"]["record"]["text"] = "p" * 7000
    data["thread"]["post"]["record"].pop("facets", None)
    data["thread"]["replies"][0]["post"]["record"]["text"] = "r" * 7000
    reader = InProcess((200, data))
    result, _ = gate_run(["bluesky", "read", f"at://bsky.app/app.bsky.feed.post/{ROOT}"], tmp_path, reader)
    if "output_file" in result["meta"]:
        result = json.loads(Path(result["meta"]["output_file"]).read_text(encoding="utf-8"))
    post, first_reply = result["items"][:2]
    assert post["text"].startswith("p" * 7000)
    assert first_reply["text"].startswith("r" * gate.COMMENT_LIMIT) and "cut by hermes-social-reader" in first_reply["text"]


@pytest.mark.parametrize("argv", [
    ["bluesky", "read", "x", "--depth", "5"],
    ["bluesky", "feed", "bsky.app", "--replies", "5"],
    ["bluesky", "search", "hello"],
])
def test_flags_and_actions_outside_the_table_are_refused_by_the_gate(argv, tmp_path):
    result, code = gate_run(argv, tmp_path, InProcess())
    assert code == 2 and result["error"]["code"] == "usage"


def test_bluesky_is_a_known_channel_for_channels_off(tmp_path):
    home = tmp_path
    home.mkdir(exist_ok=True)
    (home / f"{gate.NAME}.json").write_text(json.dumps({"channels_off": ["bluesky"]}), encoding="utf-8")
    result, code = gate_run(["bluesky", "feed", "bsky.app"], home, InProcess())
    assert code == 2 and result["error"]["code"] == "config"
    assert not any("unknown channel" in n for n in result["meta"]["notes"])


# --- fixes after the code review of 1.1 ---------------------------------------------------------------------

def test_reposts_by_an_author_hiding_from_logged_out_readers_are_left_out(capsys):
    data = fixture("feed.json")
    label = {"src": OFFICIAL, "uri": f"at://{OFFICIAL}/app.bsky.actor.profile/self", "val": "!no-unauthenticated",
             "cts": "2026-12-16T18:24:50Z"}
    for row in data["feed"]:
        if row.get("reason", {}).get("by"):
            row["reason"]["by"]["labels"] = [label]
    _, result = feed(capsys, body=data)
    assert not any("repost_by" in i["raw"] for i in result["items"])
    only_reposts = {"feed": [e for e in data["feed"] if e.get("reason", {}).get("by")]}
    code, result = feed(capsys, body=only_reposts)
    assert code == 1 and result["error"]["code"] == "not_found" and "not signed in" in result["error"]["message"]


@pytest.mark.parametrize("shown, uri, expected", [
    ("https://example.com/very/long/pa...", "https://example.com/very/long/path", "https://example.com/very/long/path"),
    ("atmochi.pet", "https://atmochi.pet/", "https://atmochi.pet/"),
    ("...", "https://example.com/x", "... (https://example.com/x)"),
    ("here", "https://example.com/x", "here (https://example.com/x)"),
])
def test_link_text_becomes_the_full_address_only_when_it_is_that_address(shown, uri, expected):
    assert bluesky_read._link(shown, uri) == expected


def test_a_lone_surrogate_in_a_post_does_not_break_the_read(capsys):
    data = fixture("thread.json")
    data["thread"]["post"]["record"]["text"] = "broken \ud83d emoji"  # JSON allows it: "\\ud83d" alone
    code, result, _ = read_thread(capsys, body=data)
    assert code == 0 and result["ok"] and "broken" in result["items"][0]["text"], result["error"]


@pytest.mark.parametrize("status", [301, 302])
def test_a_redirect_page_is_a_failed_answer_not_a_block(status, capsys):
    api = Api(status, b"<html><head><title>302 Found</title></head></html>")
    code, result = run(["bluesky", "read", "--", f"at://bsky.app/app.bsky.feed.post/{ROOT}"], capsys, api)
    assert code == 1 and result["error"]["code"] == "upstream_error"


def test_a_hidden_pinned_post_is_counted_once(capsys):
    data = fixture("feed.json")
    hidden = next(e for e in data["feed"] if e["post"]["uri"].endswith("3n3mvo764cs2u"))
    _, result = feed(capsys, body={"feed": [hidden, {"post": hidden["post"]}]}, author="bsky.app")
    assert any("Skipped 1 post " in n for n in result["meta"]["notes"])


def test_a_quote_of_a_record_that_is_not_a_post_has_no_empty_link(capsys):
    data = fixture("feed.json")
    row = next(e for e in data["feed"] if e["post"]["uri"].endswith("3n4uxvt5rns2s"))
    row["post"]["embed"]["record"]["uri"] = f"at://{OFFICIAL}/app.bsky.feed.generator/whats-hot"
    _, result = feed(capsys, body={"feed": [row]})
    assert "(None)" not in result["items"][0]["text"]


HIDING = {"src": "did:plc:hiddenowneraaaaaaaaaaaaa", "uri": "at://did:plc:hiddenowneraaaaaaaaaaaaa/app.bsky.actor.profile/self",
          "val": "!no-unauthenticated", "cts": "2026-12-16T18:24:50Z"}
OWNER = {"did": "did:plc:hiddenowneraaaaaaaaaaaaa", "handle": "hidden.example.com", "labels": [HIDING]}


def owners_feed(*, own_post, open_repost):
    """The feed of an owner who hides from logged-out readers: own posts carry the label on their author,
    reposts of open posts carry it on `reason.by`."""
    data = fixture("feed.json")
    open_post = next(e for e in data["feed"] if e["post"]["uri"].endswith("3n4nsllwo622v"))["post"]
    rows = []
    if own_post:
        rows.append({"post": {**open_post, "uri": "at://did:plc:hiddenowneraaaaaaaaaaaaa/app.bsky.feed.post/3own",
                              "author": OWNER}})
    if open_repost:
        rows.append({"post": open_post, "reason": {"$type": "app.bsky.feed.defs#reasonRepost", "by": OWNER,
                                                    "indexedAt": "2026-12-16T21:56:42.946Z"}})
    return {"feed": rows}


@pytest.mark.parametrize("own_post, open_repost", [(False, True), (True, True)])
def test_the_feed_of_an_owner_hiding_from_logged_out_readers_is_refused_whole(own_post, open_repost, capsys):
    code, result = feed(capsys, body=owners_feed(own_post=own_post, open_repost=open_repost),
                        author="hidden.example.com")
    assert code == 1 and result["error"]["code"] == "not_found" and not result["items"]


def test_a_hidden_strangers_post_in_an_open_feed_is_only_left_out(capsys):
    _, result = feed(capsys)  # bsky.app reposts a labelled author once
    assert result["ok"] and len(result["items"]) == 8


def test_a_403_with_an_xrpc_error_is_a_block_that_pauses(capsys):
    # The public host refuses with 403 (an HTML page for search); a 403 is never taken for a missing post.
    api = Api(403, {"error": "Forbidden", "message": "forbidden"})
    code, result = run(["bluesky", "read", "--", f"at://bsky.app/app.bsky.feed.post/{ROOT}"], capsys, api)
    assert code == 1 and result["error"]["code"] == "blocked"


def test_one_labelled_own_post_refuses_the_owners_whole_feed(capsys):
    # The label is on the owner's own post only; the repost's `by` came without labels. The owner asked not to be
    # shown: the reposts are theirs too.
    data = owners_feed(own_post=True, open_repost=True)
    data["feed"][1]["reason"]["by"] = {k: v for k, v in OWNER.items() if k != "labels"}
    code, result = feed(capsys, body=data, author="hidden.example.com")
    assert code == 1 and result["error"]["code"] == "not_found" and not result["items"]
    # Wherever on the page the label stands: here the limit is reached by the repost before it.
    data["feed"].reverse()
    code, result = feed(capsys, "--limit", "1", body=data, author="hidden.example.com")
    assert code == 1 and result["error"]["code"] == "not_found" and not result["items"]


def test_past_the_limit_a_strangers_hidden_post_changes_nothing(capsys):
    rows = fixture("feed.json")["feed"]
    shown = next(e for e in rows if e["post"]["uri"].endswith("3n4nsllwo622v"))
    hidden = {"post": {**shown["post"], "uri": "at://did:plc:hiddenowneraaaaaaaaaaaaa/app.bsky.feed.post/3x",
                       "author": OWNER}}
    _, result = feed(capsys, "--limit", "1", body={"feed": [shown, hidden]})
    assert result["ok"] and len(result["items"]) == 1
    assert not any("Skipped" in n for n in result["meta"]["notes"])  # it is not one of the post asked for


# --- feed pages: Bluesky assembles the author's threads per page ------------------------------------------
# Measured 19.12.2026 on bsky.app's own feed: `limit=3` with posts_and_author_threads came back with 2 entries
# (the pin and one post), and a 5-post page left out a thread of the author's own replies that pages of 12, 30
# and 100 all show; pages of 30 joined by the cursor gave exactly the posts of one 60-post page. So the reader
# asks for pages of at least 30, follows the cursor while it is short of --limit, and stops after 3 requests.

class Pages:
    """A fake `ctx.transport` that answers by the `cursor` parameter: {cursor or None: (status, body)}."""

    def __init__(self, pages):
        self.pages, self.urls = pages, []

    def __call__(self, method, url, headers, body):
        self.urls.append(url)
        cursor = parse_qs(urlsplit(url).query).get("cursor", [None])[0]
        status, data = self.pages[cursor]
        return status, json.dumps(data).encode()

    def params(self, n):
        return {k: v[0] for k, v in parse_qs(urlsplit(self.urls[n]).query).items()}


def own_posts(*rkeys):
    """Plain posts of bsky.app, built from a real one of the fixture, with the given record keys."""
    data = fixture("feed.json")
    post = next(e for e in data["feed"] if e["post"]["uri"].endswith("3n4nsllwo622v"))["post"]
    return [{"post": {**post, "uri": f"at://{OFFICIAL}/app.bsky.feed.post/{rkey}", "cid": f"cid{rkey}"}}
            for rkey in rkeys]


def page(rkeys, cursor=None):
    return {"feed": own_posts(*rkeys), **({"cursor": cursor} if cursor else {})}


def paged_feed(capsys, pages, *extra):
    api = Pages(pages)
    code, result = run(["bluesky", "feed", *extra, "--", "bsky.app"], capsys, api)
    return code, result, api


def test_a_small_limit_still_asks_for_a_page_of_thirty(capsys):
    _, _, api = paged_feed(capsys, {None: (200, page(["p1", "p2", "p3"]))}, "--limit", "3")
    assert api.params(0)["limit"] == "30" and len(api.urls) == 1


def test_a_short_page_is_followed_by_the_next_until_the_limit(capsys):
    pages = {None: (200, page(["p1", "p2"], "c1")), "c1": (200, page(["p3", "p4"], "c2"))}
    code, result, api = paged_feed(capsys, pages, "--limit", "3")
    assert code == 0 and ids(result) == ["p1", "p2", "p3"] and len(api.urls) == 2
    first, second = api.params(0), api.params(1)
    assert first["includePins"] == "true" and "cursor" not in first
    assert second["cursor"] == "c1" and "includePins" not in second
    assert second["filter"] == "posts_and_author_threads" and second["actor"] == "bsky.app"


def test_a_feed_that_ends_is_not_asked_again(capsys):
    code, result, api = paged_feed(capsys, {None: (200, page(["p1", "p2"]))}, "--limit", "5")
    assert code == 0 and ids(result) == ["p1", "p2"] and len(api.urls) == 1
    assert not any("Stopped" in n for n in result["meta"]["notes"])


def test_paging_stops_after_three_requests_and_says_so(capsys):
    pages = {None: (200, page(["p1"], "c1")), "c1": (200, page(["p2"], "c2")), "c2": (200, page(["p3"], "c3")),
             "c3": (200, page(["p4"], "c4"))}
    code, result, api = paged_feed(capsys, pages, "--limit", "10")
    assert code == 0 and ids(result) == ["p1", "p2", "p3"] and len(api.urls) == 3
    assert any("Stopped after 3 requests" in n and "3 posts" in n for n in result["meta"]["notes"])


def test_a_page_with_nothing_new_ends_the_reading(capsys):
    # The pin comes again in its place by date; a page made only of posts already read must not loop.
    pages = {None: (200, page(["p1", "p2"], "c1")), "c1": (200, page(["p2", "p1"], "c2")),
             "c2": (200, page(["p3"]))}
    code, result, api = paged_feed(capsys, pages, "--limit", "10")
    assert code == 0 and ids(result) == ["p1", "p2"] and len(api.urls) == 2


def test_an_error_on_a_later_page_keeps_the_posts_read_and_reports_it(capsys):
    pages = {None: (200, page(["p1", "p2"], "c1")), "c1": (429, {"error": "RateLimitExceeded"})}
    code, result, api = paged_feed(capsys, pages, "--limit", "5")
    assert ids(result) == ["p1", "p2"] and result["error"]["code"] == "rate_limited"
    assert any("page 2" in n for n in result["meta"]["notes"])


def test_an_owner_hiding_on_a_later_page_still_refuses_the_whole_feed(capsys):
    # Page 1 holds only an open post they reposted; their own labelled post comes on page 2.
    hidden = owners_feed(own_post=True, open_repost=False)
    pages = {None: (200, page(["p1"], "c1")), "c1": (200, hidden)}
    api = Pages(pages)
    code, result = run(["bluesky", "feed", "--limit", "5", "--", "hidden.example.com"], capsys, api)
    assert len(api.urls) == 2
    assert code == 1 and result["error"]["code"] == "not_found" and not result["items"]


# --- code review 19.12.2026 (Antigravity Neon, Fable 5.2) -------------------------------------------------

def test_an_owner_hiding_on_the_first_page_is_refused_after_one_request(capsys):
    # F) the refusal is certain after page 1: no more pages are read.
    hidden = owners_feed(own_post=True, open_repost=False)
    api = Pages({None: (200, {**hidden, "cursor": "c1"}), "c1": (200, page(["p1"], "c2")), "c2": (200, page(["p2"]))})
    code, result = run(["bluesky", "feed", "--limit", "5", "--", "hidden.example.com"], capsys, api)
    assert code == 1 and result["error"]["code"] == "not_found" and len(api.urls) == 1


def test_a_page_without_a_readable_post_stops_with_a_note(capsys):
    pages = {None: (200, page(["p1"], "c1")), "c1": (200, {"feed": [{"post": None}, {}], "cursor": "c2"}),
             "c2": (200, page(["p2"]))}
    code, result, api = paged_feed(capsys, pages, "--limit", "5")
    assert code == 0 and ids(result) == ["p1"] and len(api.urls) == 2
    assert any("Stopped" in n for n in result["meta"]["notes"])


def test_a_rate_limit_on_a_later_page_keeps_the_posts_marks_them_partial_and_pauses(tmp_path):
    class PagedReader:
        calls = 0

        def __call__(self, argv, env, timeout):
            self.calls += 1
            api = Pages({None: (200, page(["p1", "p2"], "c1")), "c1": (429, {"error": "RateLimitExceeded"})})
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = entry.main(argv, entry.Context(environ={}, transport=api, sleep=no_sleep))
            return code, out.getvalue().encode()

    result, code = gate_run(["bluesky", "feed", "--limit", "5", "bsky.app"], tmp_path, PagedReader())
    assert [i["id"].rsplit("/", 1)[1] for i in result["items"]] == ["p1", "p2"]
    assert result["error"]["code"] == "rate_limited" and result["meta"]["partial"] is True
    state = json.loads((tmp_path / "cache" / gate.NAME / "state.json").read_text(encoding="utf-8"))
    assert set(state["stops"]) == {"bluesky"}
