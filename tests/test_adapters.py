"""The Reddit and LinkedIn reads end to end in the reader process, with only the network replaced.

Requirements:
- `reddit read` takes the links people actually paste: a post on www/old/new/np/m.reddit.com, a link to one
  comment (the comment becomes the focus), redd.it short links, `t3_<id>`, a bare ID and the `.json` form.
  Anything else is a usage error, not a guess.
- A share link (`/s/...`) needs live Reddit to resolve, so it is refused before any request, and the refusal
  tells the user to send the thread's permanent link instead.
- `--comments` accepts 0 to 200; outside that range the read stops with a usage error before any request.
- A post read from Arctic Shift returns the post as `t3_<id>` with its title, body, author and counts, after
  exactly one request to arctic-shift.photon-reddit.com that names this plugin in its User-Agent.
- An Arctic Shift HTTP 429 stops the read as `rate_limited` without a retry, and the message says when the
  limit resets. An HTTP 422 "Timeout" stays `upstream_error` and carries both "HTTP 422" and the archive's
  "Timeout" text: that is what the gate retries once (`gate.reddit_timeout`).
- A link to a comment reads that comment's branch (or the comment itself by ID when at most one comment is
  asked for), puts the linked comment first and says the read was focused on it.
- `linkedin read` of a public post page returns the post (author, text, counts, comments) after exactly one
  request with this plugin's User-Agent. A redirect to sign-in is `auth_failed`, LinkedIn's HTTP 999 is
  `blocked`, and a profile address (`/in/...`) is a usage error without a request.

The network is replaced in two ways: (a) a fake `ctx.transport` `(method, url, headers, body) -> (status,
bytes)`, as research-sources' channel tests do; (b) a fake `rsrc.http.single_hop_response`, which is what the
reader calls in production (`entry.own_agent_transport`), returning headers as `http.client.HTTPMessage`
the way urllib does. The parsers and adapters themselves run unchanged.
"""

import json
from http.client import HTTPMessage
from urllib.parse import parse_qs, urlsplit

import pytest

from rsrc import http
from rsrc.channels.x import x_helpers
from socialreader import entry, gate, reddit_read

ARCHIVE_HOST = "arctic-shift.photon-reddit.com"
POST = {"id": "abc123", "subreddit": "Python", "title": "A title", "selftext": "Body text", "author": "someone",
        "created_utc": 1765000000, "retrieved_on": 1765003600, "score": 42, "num_comments": 7,
        "permalink": "/r/Python/comments/abc123/a_title/", "is_self": True, "domain": "self.Python",
        "url": "https://www.reddit.com/r/Python/comments/abc123/a_title/"}


def comment(id_, parent, body, score, replies=None):
    return {"kind": "t1", "data": {"id": id_, "link_id": "t3_abc123", "parent_id": parent, "body": body,
                                   "author": "user_" + id_, "created_utc": 1765001000, "score": score,
                                   "replies": {"kind": "Listing", "data": {"children": replies}} if replies else ""}}


def no_sleep(seconds):
    pytest.fail(f"the read slept {seconds} s: a retry or spacing where none is expected")


def run(argv, capsys, ctx):
    code = entry.main(argv, ctx)
    return code, json.loads(capsys.readouterr().out)


def refuse_network(*args, **kwargs):
    pytest.fail("a request was made")


# --- (b): the production path, entry.own_agent_transport -> http.single_hop_response ----------------------

def serve(monkeypatch, status, body, headers=None):
    """Answer every single-hop request with one response; return the list of (method, url, headers) sent."""
    seen = []

    def fake(method, url, request_headers, request_body, *, limit=None):
        seen.append((method, url, dict(request_headers or {})))
        message = HTTPMessage()
        for key, value in (headers or {}).items():
            message[key] = value
        return status, message, body

    monkeypatch.setattr(http, "single_hop_response", fake)
    return seen


def production_ctx():
    return entry.Context(environ={}, sleep=no_sleep)  # default transport: what the gate's reader process uses


def assert_own_agent(seen):
    agents = [value for _, _, headers in seen for key, value in headers.items() if key.lower() == "user-agent"]
    assert agents == [x_helpers.USER_AGENT] * len(seen)


# --- reddit: link parsing ----------------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("https://www.reddit.com/r/Python/comments/AbC123/a_title/", ("abc123", None)),
    ("https://old.reddit.com/r/Python/comments/abc123/a_title/", ("abc123", None)),
    ("https://new.reddit.com/r/Python/comments/abc123/a_title/", ("abc123", None)),
    ("https://np.reddit.com/r/Python/comments/abc123/a_title/", ("abc123", None)),
    ("https://m.reddit.com/r/Python/comments/abc123/a_title/?utm_source=share", ("abc123", None)),
    ("https://reddit.com/comments/abc123", ("abc123", None)),
    ("https://www.reddit.com/r/Python/comments/abc123/a_title/def456/", ("abc123", "def456")),
    ("https://www.reddit.com/r/Python/comments/abc123/a_title/DEF456/?context=3", ("abc123", "def456")),
    ("https://redd.it/abc123", ("abc123", None)),
    ("reddit.com/r/Python/comments/abc123/a_title/", ("abc123", None)),  # without https://
    ("old.reddit.com/r/Python/comments/abc123/a_title/def456/", ("abc123", "def456")), ("redd.it/abc123", ("abc123", None)),
    ("t3_abc123", ("abc123", None)),
    ("  abc123 ", ("abc123", None)),
    ("https://www.reddit.com/r/Python/comments/abc123/a_title/.json", ("abc123", None)),
    ("https://www.reddit.com/r/Python/comments/abc123.json", ("abc123", None)),
])
def test_parse_post_reads_the_links_people_paste(value, expected):
    assert reddit_read.parse_post(value) == expected


@pytest.mark.parametrize("value", [
    "", "abc", "not a reddit link", "https://example.com/r/Python/comments/abc123/a_title/",
    "https://www.reddit.com/r/Python/", "https://www.reddit.com/r/Python/comments/abc123/a_title/def456/extra",
    "https://redd.it/", "t1_abc123", "abc-123",
    "example.com/r/Python/comments/abc123/", "reddit.com.example.com/r/Python/comments/abc123/",
    "example.com/reddit.com/r/Python/comments/abc123/", "user@reddit.com/r/Python/comments/abc123/",
])
def test_parse_post_refuses_what_is_not_a_post(value):
    assert reddit_read.parse_post(value) is None


def test_a_garbage_post_is_a_usage_error_without_a_request(capsys):
    code, result = run(["reddit", "read", "not a reddit link"], capsys, entry.Context(environ={}, transport=refuse_network))
    assert code == 2 and result["error"]["code"] == "usage" and "not a Reddit post" in result["error"]["message"]


def test_a_share_link_is_refused_without_a_request(capsys):
    url = "https://www.reddit.com/r/Python/s/AbCdEf123"
    code, result = run(["reddit", "read", url], capsys, entry.Context(environ={}, transport=refuse_network))
    assert code == 2 and result["error"]["code"] == "usage"
    assert "permanent link" in result["error"]["message"]


@pytest.mark.parametrize("count", ["-1", "201"])
def test_comments_outside_0_to_200_are_a_usage_error_without_a_request(count, capsys):
    code, result = run(["reddit", "read", "--comments", count, "abc123"], capsys,
                       entry.Context(environ={}, transport=refuse_network))
    assert code == 2 and result["error"]["code"] == "usage" and "--comments" in result["error"]["message"]


@pytest.mark.parametrize("count", ["0", "200"])
def test_comments_0_and_200_are_accepted(count, capsys):
    urls = []

    def transport(method, url, headers, body):
        urls.append(url)
        return 200, json.dumps({"data": [POST]}).encode()

    code, result = run(["reddit", "read", "--comments", count, "abc123"], capsys,
                       entry.Context(environ={}, transport=transport, sleep=no_sleep))
    assert result["error"] is None or result["error"]["code"] != "usage"
    assert urls and urlsplit(urls[0]).path == "/api/posts/ids"
    assert result["input"]["comments"] == int(count)


# --- reddit: Arctic Shift through the reader (b) -----------------------------------------------------------

def test_a_post_read_returns_the_post_after_one_request_with_our_agent(monkeypatch, capsys):
    seen = serve(monkeypatch, 200, json.dumps({"data": [POST]}).encode(), {"Content-Type": "application/json"})
    code, result = run(["reddit", "read", "--comments", "0", "https://old.reddit.com/r/Python/comments/abc123/x/"],
                       capsys, production_ctx())
    assert code == 0 and result["ok"] is True and result["backend"] == "arctic-shift"
    [item] = result["items"]
    assert item["id"] == "t3_abc123" and item["url"] == "https://www.reddit.com/r/Python/comments/abc123/"
    assert (item["title"], item["text"], item["author"]) == ("A title", "Body text", "someone")
    assert item["engagement"] == {"score": 42, "comments": 7}
    assert item["published_at"] == "2025-12-06T05:46:40Z"
    assert "Comments were not requested." in result["meta"]["notes"]
    [(method, url, _)] = seen
    parts = urlsplit(url)
    assert (method, parts.scheme, parts.netloc, parts.path) == ("GET", "https", ARCHIVE_HOST, "/api/posts/ids")
    assert parse_qs(parts.query) == {"ids": ["abc123"]}
    assert_own_agent(seen)


def test_a_429_is_rate_limited_with_the_reset_time_and_no_retry(monkeypatch, capsys):
    seen = serve(monkeypatch, 429, b'{"error":"Too many requests"}', {"Retry-After": "37"})
    code, result = run(["reddit", "read", "abc123"], capsys, production_ctx())
    assert code == 1 and result["ok"] is False
    assert result["error"]["code"] == "rate_limited"
    assert "reset in 37 s" in result["error"]["message"]
    assert len(seen) == 1 and result["meta"]["attempts"][0]["requests"] == 1
    assert_own_agent(seen)


def test_a_422_timeout_is_the_upstream_error_the_gate_retries(monkeypatch, capsys):
    seen = serve(monkeypatch, 422, b'{"error":"Timeout. Maybe slow down a bit"}', {"Content-Type": "application/json"})
    code, result = run(["reddit", "read", "abc123"], capsys, production_ctx())
    assert code == 1 and result["error"]["code"] == "upstream_error"
    assert "HTTP 422" in result["error"]["message"] and "Timeout" in result["error"]["message"]
    assert gate.reddit_timeout(result)
    assert len(seen) == 1


# --- reddit: a thread too large for the comment tree (a) ---------------------------------------------------
# Requirement: on a very large thread Arctic Shift answers the comment tree with HTTP 422 "Timeout" every time
# (live, r/IAmA z1c9z, 19.12.2026), while its flat comment search answers in seconds. The read then still
# returns the post and the best-scored comments from that search, says so in the notes, and is ok.

TREE_TIMEOUT = (422, b'{"error":"Timeout. Maybe slow down a bit"}')


def flat(id_, parent, body, score):
    return {**comment(id_, parent, body, score)["data"], "replies": None}


def big_thread_transport(calls, search):
    """posts/ids answers the post, comments/tree times out, comments/search answers `search` (rows or a status)."""
    def transport(method, url, headers, body):
        parts = urlsplit(url)
        path = parts.path.removeprefix("/api/")
        calls.append((path, parse_qs(parts.query)))
        if path == "posts/ids":
            return 200, json.dumps({"data": [POST]}).encode()
        if path == "comments/tree":
            return TREE_TIMEOUT
        if path == "comments/search":
            return search if isinstance(search, tuple) else (200, json.dumps({"data": search}).encode())
        pytest.fail(f"unexpected request to {path}")
    return transport


def test_a_tree_timeout_falls_back_to_the_flat_comment_search(capsys):
    calls = []
    rows = [flat("aaa111", "t3_abc123", "Early, low", 2), flat("bbb222", "t3_abc123", "Early, top", 900),
            flat("ccc333", "t1_bbb222", "Reply to top", 50), flat("ddd444", "t1_zzz999", "Reply to unfetched", 70)]
    transport = big_thread_transport(calls, rows)
    code, result = run(["reddit", "read", "--comments", "3", "abc123"], capsys,
                       entry.Context(environ={}, transport=transport, sleep=no_sleep))
    assert code == 0 and result["ok"] is True and result["error"] is None
    assert [path for path, _ in calls] == ["posts/ids", "comments/tree", "comments/search"]
    assert calls[2][1] == {"link_id": ["abc123"], "limit": ["100"], "sort": ["asc"]}
    assert [i["id"] for i in result["items"]] == ["t3_abc123", "t1_bbb222", "t1_ddd444", "t1_ccc333"]
    depths = {i["id"]: i["raw"]["attrs"]["depth"] for i in result["items"][1:]}
    assert depths == {"t1_bbb222": "0", "t1_ddd444": None, "t1_ccc333": "1"}
    assert any("comment search" in note and "422" in note for note in result["meta"]["notes"])
    assert [a["outcome"] for a in result["meta"]["attempts"]] == ["upstream_error", "ok"]


def test_a_failed_fallback_keeps_the_post_and_the_timeout_for_the_gate(capsys):
    calls = []
    transport = big_thread_transport(calls, (500, b"<html>down</html>"))
    code, result = run(["reddit", "read", "abc123"], capsys,
                       entry.Context(environ={}, transport=transport, sleep=no_sleep))
    assert code == 1 and result["ok"] is False
    assert [i["id"] for i in result["items"]] == ["t3_abc123"]
    assert gate.reddit_timeout(result)  # the gate still retries the whole read once
    assert [path for path, _ in calls] == ["posts/ids", "comments/tree", "comments/search"]


def test_no_comments_asked_means_no_tree_and_no_fallback(capsys):
    calls = []
    code, result = run(["reddit", "read", "--comments", "0", "abc123"], capsys,
                       entry.Context(environ={}, transport=big_thread_transport(calls, []), sleep=no_sleep))
    assert code == 0 and [path for path, _ in calls] == ["posts/ids"]


# --- reddit: a link to a comment (a) -----------------------------------------------------------------------

def archive_transport(routes, calls):
    """Arctic Shift as a fake ctx.transport: `routes` maps an API path to the rows it answers."""
    def transport(method, url, headers, body):
        parts = urlsplit(url)
        assert parts.netloc == ARCHIVE_HOST
        path = parts.path.removeprefix("/api/")
        calls.append((path, parse_qs(parts.query)))
        if path not in routes:
            pytest.fail(f"unexpected request to {path}")
        return 200, json.dumps({"data": routes[path]}).encode()
    return transport


def test_a_comment_link_reads_the_comment_branch_first(capsys):
    calls = []
    tree = [comment("def456", "t3_abc123", "The linked comment", 3,
                    replies=[comment("ghi789", "t1_def456", "A reply", 10)])]
    transport = archive_transport({"posts/ids": [POST], "comments/tree": tree}, calls)
    url = "https://www.reddit.com/r/Python/comments/abc123/a_title/def456/"
    code, result = run(["reddit", "read", url], capsys, entry.Context(environ={}, transport=transport, sleep=no_sleep))
    assert code == 0 and result["ok"] is True
    assert [path for path, _ in calls] == ["posts/ids", "comments/tree"]
    assert calls[1][1] == {"link_id": ["abc123"], "limit": ["200"], "parent_id": ["t1_def456"]}
    assert [item["id"] for item in result["items"]] == ["t3_abc123", "t1_def456", "t1_ghi789"]
    assert result["items"][1]["raw"]["linked"] is True and result["items"][1]["text"] == "The linked comment"
    assert result["input"]["comment_id"] == "def456"
    assert "Focused on comment t1_def456." in result["meta"]["notes"]


def test_a_comment_link_with_one_comment_looks_the_comment_up_by_id(capsys):
    calls = []
    row = comment("def456", "t3_abc123", "The linked comment", 3)["data"]
    transport = archive_transport({"posts/ids": [POST], "comments/ids": [row]}, calls)
    url = "https://www.reddit.com/r/Python/comments/abc123/a_title/def456/"
    code, result = run(["reddit", "read", "--comments", "1", url], capsys,
                       entry.Context(environ={}, transport=transport, sleep=no_sleep))
    assert code == 0
    assert calls == [("posts/ids", {"ids": ["abc123"]}), ("comments/ids", {"ids": ["def456"]})]
    assert [item["id"] for item in result["items"]] == ["t3_abc123", "t1_def456"]
    assert "Focused on comment t1_def456." in result["meta"]["notes"]


# --- linkedin through the reader (b) -----------------------------------------------------------------------

POST_ID = "7000000000000000000"
PERMALINK = f"https://www.linkedin.com/posts/someone_a-title-activity-{POST_ID}-abcd"
RECORD = {"@context": "http://schema.org", "@type": "SocialMediaPosting", "@id": PERMALINK, "headline": "A title",
          "articleBody": "Post body", "datePublished": "2026-12-01T10:00:00.000+00:00",
          "author": {"@type": "Person", "name": "Some One", "url": "https://www.linkedin.com/in/someone"},
          "interactionStatistic": [{"@type": "InteractionCounter", "interactionType": "http://schema.org/LikeAction",
                                    "userInteractionCount": 12}],
          "commentCount": 1,
          "comment": [{"@type": "Comment", "text": "Nice post", "author": {"@type": "Person", "name": "Other One"},
                       "datePublished": "2026-12-01T11:00:00.000+00:00"}]}
# A logged-out post page reduced to what linkedin.PostPage reads: the page key, the canonical permalink, the
# JSON-LD post record and the featured activity card. A real page carries far more markup around these.
PAGE = f"""<!DOCTYPE html><html lang="en"><head>
<title>A title | Some One | LinkedIn</title>
<meta name="pageKey" content="d_public_post">
<meta property="og:title" content="A title">
<link rel="canonical" href="{PERMALINK}">
<script type="application/ld+json">{json.dumps(RECORD)}</script>
</head><body><main>
<article class="main-feed-activity-card main-feed-activity-card--featured"
  data-featured-activity-urn="urn:li:activity:{POST_ID}" data-activity-urn="urn:li:activity:{POST_ID}"></article>
</main></body></html>""".encode()


def test_a_public_post_page_is_read_after_one_request_with_our_agent(monkeypatch, capsys):
    seen = serve(monkeypatch, 200, PAGE, {"Content-Type": "text/html; charset=utf-8"})
    code, result = run(["linkedin", "read", PERMALINK], capsys, production_ctx())
    assert code == 0 and result["ok"] is True and result["backend"] == "linkedin-public"
    post, reply = result["items"]
    assert post["id"] == POST_ID and post["url"] == PERMALINK + "/"
    assert (post["author"], post["text"], post["title"]) == ("Some One", "Post body", "A title")
    assert post["published_at"] == "2026-12-01T10:00:00.000+00:00"
    assert post["engagement"] == {"reactions": 12, "comments": 1}
    assert (reply["text"], reply["author"], reply["raw"]) == ("Nice post", "Other One", {"kind": "comment", "post_id": POST_ID})
    [(method, url, _)] = seen
    assert (method, url) == ("GET", f"https://www.linkedin.com/feed/update/urn:li:activity:{POST_ID}/")
    assert_own_agent(seen)


@pytest.mark.parametrize("status, location", [
    (302, "https://www.linkedin.com/authwall?trk=public_post&sessionRedirect=x"),
    (303, "/login?session_redirect=x"),
])
def test_a_redirect_to_sign_in_is_auth_failed(monkeypatch, capsys, status, location):
    seen = serve(monkeypatch, status, b"", {"Location": location})
    code, result = run(["linkedin", "read", PERMALINK], capsys, production_ctx())
    assert code == 1 and result["error"]["code"] == "auth_failed" and result["items"] == []
    assert len(seen) == 1
    assert_own_agent(seen)


def test_http_999_is_blocked(monkeypatch, capsys):
    seen = serve(monkeypatch, 999, b"", {"Content-Length": "0"})
    code, result = run(["linkedin", "read", PERMALINK], capsys, production_ctx())
    assert code == 1 and result["error"]["code"] == "blocked" and "999" in result["error"]["message"]
    assert len(seen) == 1


def test_a_profile_address_is_a_usage_error_without_a_request(monkeypatch, capsys):
    monkeypatch.setattr(http, "single_hop_response", refuse_network)
    code, result = run(["linkedin", "read", "https://www.linkedin.com/in/someone"], capsys, production_ctx())
    assert code == 2 and result["error"]["code"] == "usage" and "post" in result["error"]["message"]
    assert result["meta"]["attempts"] == []
