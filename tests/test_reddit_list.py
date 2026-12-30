"""`reddit list`: a subreddit's latest posts from the Arctic Shift archive, end to end in the reader process and
through the gate, with only the network replaced.

Requirements, in the user's terms:
- The subreddit can be named as people write it: `python`, `r/python`, `/r/python` or a reddit.com link into it.
  A name Reddit cannot have, another site, or a user page is a usage error before any request.
- `--limit` is 1-100 (default 25) and `--since` a date (YYYY-MM-DD, from midnight UTC); outside that, a usage
  error without a request.
- One request to arctic-shift.photon-reddit.com, with this plugin's User-Agent, never following a redirect. It
  asks for the newest posts first and, because most fresh posts in the archive are removed, one full page of 100.
- The answer holds the first `--limit` posts a reader can still see, newest first. Posts the archive marks as
  removed or deleted are skipped and counted; records that are malformed or from another subreddit are skipped
  and counted; when fewer readable posts than asked remain, the notes say so.
- The notes give the date of the newest post, so the archive's delay is visible.
- An empty list is "nothing found" (exit 66), and the notes say what that can mean without guessing which.
- The archive's "Timeout" (HTTP 422) is retried once after a pause, and the final error says to try again later;
  another HTTP 422 is not retried. A 429 pauses Reddit.
- When the archive is down (it redirects to itself, or answers HTTP 5xx), `reddit list` and `reddit read` say that the
  archive is not working and to try again later. An outage is not a refusal: it does not pause Reddit, so the first
  call after the archive is back reads. A real refusal (HTTP 403, a Cloudflare challenge) still pauses it.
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
from socialreader import entry, gate, reddit_read

FIXTURE = Path(__file__).parent / "fixtures" / "reddit_list" / "python.json"
HOST = "arctic-shift.photon-reddit.com"
READABLE = ["t3_1yn8exc", "t3_1ymrd03", "t3_1ymoi8v", "t3_1ymfqji", "t3_1ym7itc"]
TIMEOUT = b'{"data":null,"error":"Timeout. Maybe slow down a bit"}'


def page():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def no_sleep(seconds):
    pytest.fail(f"the read slept {seconds} s")


def refuse_network(*args, **kwargs):
    pytest.fail("a request was made")


class Archive:
    def __init__(self, status, body):
        self.status, self.body, self.urls = status, body, []

    def __call__(self, method, url, headers, body):
        self.urls.append(url)
        return self.status, self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()

    def query(self):
        parts = urlsplit(self.urls[0])
        return parts.netloc, parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}


def run(argv, capsys, transport):
    code = entry.main(argv, entry.Context(environ={}, transport=transport, sleep=no_sleep))
    return code, json.loads(capsys.readouterr().out)


def listing(capsys, *extra, body=None, status=200, sub="python"):
    archive = Archive(status, page() if body is None else body)
    code, result = run(["reddit", "list", *extra, "--", sub], capsys, archive)
    return code, result, archive


# --- input ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("python", "python"), ("r/Python", "Python"), ("/r/python", "python"), ("R/python/", "python"),
    (" learnpython ", "learnpython"), ("https://www.reddit.com/r/Python/", "Python"),
    ("https://old.reddit.com/r/python/comments/abc123/a_title/", "python"),
    ("https://reddit.com/r/python", "python"), ("https://www.reddit.com/r/python/top/?t=week", "python"),
    ("https://sh.reddit.com/r/python/", "python"), ("reddit.com/r/python", "python"), ("www.reddit.com/r/Python/", "Python"),
])
def test_subreddits_as_people_write_them(value, expected):
    assert reddit_read.parse_subreddit(value) == expected


@pytest.mark.parametrize("value", [
    "", "r/", "py thon", "python!", "r/python/extra", "u/someone", "https://www.reddit.com/user/someone/",
    "https://example.com/r/python", "example.com/r/python", "reddit.com.example.com/r/python",
    "https://www.reddit.com/r/", "a" * 22,
])
def test_anything_else_is_not_a_subreddit(value):
    assert reddit_read.parse_subreddit(value) is None


@pytest.mark.parametrize("argv, words", [
    (["reddit", "list", "py thon"], "not a subreddit"),
    (["reddit", "list", "--limit", "0", "--", "python"], "--limit"),
    (["reddit", "list", "--limit", "101", "--", "python"], "--limit"),
    (["reddit", "list", "--since", "yesterday", "--", "python"], "--since"),
])
def test_bad_input_is_a_usage_error_without_a_request(argv, words, capsys):
    code, result = run(argv, capsys, refuse_network)
    assert code == 2 and result["error"]["code"] == "usage" and words in result["error"]["message"]


# --- the list ---------------------------------------------------------------------------------------------

def test_one_request_for_a_full_page_newest_first(capsys):
    code, result, archive = listing(capsys)
    host, path, params = archive.query()
    assert code == 0 and len(archive.urls) == 1
    assert host == HOST and path == "/api/posts/search"
    assert params == {"subreddit": "python", "limit": "100", "sort": "desc"}
    assert result["channel"] == "reddit" and result["action"] == "list" and result["backend"] == "arctic-shift"


def test_since_asks_from_midnight_utc(capsys):
    _, _, archive = listing(capsys, "--since", "2026-12-01")
    assert archive.query()[2]["after"] == "1796083200"


def test_readable_posts_newest_first_with_removed_and_broken_records_counted(capsys):
    _, result, _ = listing(capsys)
    assert [i["id"] for i in result["items"]] == READABLE
    first = result["items"][0]
    assert first["title"] == "Sample title 101" and first["url"].startswith("https://www.reddit.com/r/Python/comments/")
    assert first["engagement"]["comments"] is not None
    notes = " ".join(result["meta"]["notes"])
    assert "12 posts" in notes and "removed or deleted" in notes
    assert "3 records" in notes
    assert "archive" in notes.lower()


def test_the_newest_post_date_shows_the_archive_delay(capsys):
    _, result, _ = listing(capsys)
    assert any("2026-12-17T17:32:16Z" in note and "newest" in note.lower() for note in result["meta"]["notes"])


def test_limit_keeps_the_first_readable_posts(capsys):
    _, result, _ = listing(capsys, "--limit", "2")
    assert [i["id"] for i in result["items"]] == READABLE[:2]


def test_fewer_readable_posts_than_asked_are_said(capsys):
    _, result, _ = listing(capsys, "--limit", "10")
    assert any("5 of 10" in note for note in result["meta"]["notes"])


def test_an_empty_list_is_nothing_found_with_what_it_can_mean(capsys):
    code, result, _ = listing(capsys, body={"data": []})
    assert code == 66 and result["ok"] and not result["items"]
    note = " ".join(result["meta"]["notes"])
    assert "private" in note and "not exist" in note and "not be archived" in note and "does not say which" in note


def test_a_timeout_says_to_try_again_later_and_keeps_what_the_gate_retries(capsys):
    code, result, _ = listing(capsys, status=422, body=TIMEOUT)
    message = result["error"]["message"]
    assert code == 1 and result["error"]["code"] == "upstream_error"
    assert "HTTP 422" in message and "Timeout" in message and "try again" in message


# --- the production path ----------------------------------------------------------------------------------

def test_production_request_goes_once_to_the_archive_with_our_agent_and_no_redirect(monkeypatch, capsys):
    seen = []

    def fake(method, url, headers, body, *, limit=None):
        seen.append((url, dict(headers or {})))
        message = HTTPMessage()
        message["Location"] = "https://elsewhere.example.com/"
        return 302, message, b""

    monkeypatch.setattr(http, "single_hop_response", fake)
    code = entry.main(["reddit", "list", "--", "python"], entry.Context(environ={}, sleep=no_sleep))
    result = json.loads(capsys.readouterr().out)
    assert code == 1 and not result["ok"] and len(seen) == 1
    url, headers = seen[0]
    assert urlsplit(url).netloc == HOST
    assert [v for k, v in headers.items() if k.lower() == "user-agent"] == [x_helpers.USER_AGENT]


# --- through the gate -------------------------------------------------------------------------------------

class InProcess:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    def __call__(self, argv, env, timeout):
        self.calls += 1
        archive = Archive(*self.answers.pop(0))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = entry.main(argv, entry.Context(environ={}, transport=archive, sleep=no_sleep))
        return code, out.getvalue().encode()


def gate_run(argv, home, reader, slept):
    return gate.run_action(argv, {"HERMES_HOME": str(home)}, reader=reader, clock=lambda: 1_800_000_000.0,
                           sleep=slept.append)


def test_a_timeout_is_retried_once_after_a_pause(tmp_path):
    slept = []
    reader = InProcess((422, TIMEOUT), (200, page()))
    result, code = gate_run(["reddit", "list", "python"], tmp_path, reader, slept)
    assert reader.calls == 2 and slept == [gate.REDDIT_RETRY_SECONDS] and code == 0
    assert [i["id"] for i in result["items"]] == READABLE


def test_a_second_timeout_ends_with_try_again_later(tmp_path):
    slept = []
    reader = InProcess((422, TIMEOUT), (422, TIMEOUT))
    result, code = gate_run(["reddit", "list", "python"], tmp_path, reader, slept)
    assert reader.calls == 2 and code == 1 and "try again" in result["error"]["message"]


def test_another_422_is_not_retried(tmp_path):
    slept = []
    reader = InProcess((422, b'{"data":null,"error":"Invalid subreddit"}'))
    result, code = gate_run(["reddit", "list", "python"], tmp_path, reader, slept)
    assert reader.calls == 1 and slept == [] and result["error"]["code"] == "upstream_error"


def test_a_rate_limit_pauses_reddit(tmp_path):
    reader = InProcess((429, b'{"error":"Too many requests"}'))
    result, _ = gate_run(["reddit", "list", "python"], tmp_path, reader, [])
    assert result["error"]["code"] == "rate_limited"
    paused, _ = gate_run(["reddit", "read", "abc123"], tmp_path, reader, [])
    assert reader.calls == 1 and paused["error"]["code"] == "rate_limited"


# The answer of 30.12.2026: every address of the archive redirected to itself, through nginx and Cloudflare.
SELF_REDIRECT = (b"<html>\r\n<head><title>301 Moved Permanently</title></head>\r\n<body>\r\n<center><h1>301 Moved Permanently"
                 b"</h1></center>\r\n<hr><center>nginx/1.18.0 (Ubuntu)</center>\r\n</body>\r\n</html>\r\n")


@pytest.mark.parametrize("argv", [["reddit", "list", "python"], ["reddit", "read", "abc123"]], ids=["list", "read"])
@pytest.mark.parametrize("status, body", [
    (301, SELF_REDIRECT),
    (500, b'{"data":null,"error":"Technical difficulties"}'),  # 28.12.2026
    (530, b"<html><title>Cloudflare Tunnel error | Error 1033</title></html>"),
], ids=["redirect-to-itself", "http-500", "http-530"])
def test_an_outage_of_the_archive_is_named_and_does_not_pause_reddit(status, body, argv, tmp_path):
    slept = []
    reader = InProcess((status, body), (200, page()))
    result, code = gate_run(argv, tmp_path, reader, slept)
    message = result["error"]["message"]
    assert code == 1 and result["error"]["code"] == "upstream_error"
    assert "archive" in message and "not working" in message and "later" in message and f"HTTP {status}" in message
    assert reader.calls == 1 and slept == []
    back, code = gate_run(["reddit", "list", "python"], tmp_path, reader, slept)
    assert code == 0 and [i["id"] for i in back["items"]] == READABLE


@pytest.mark.parametrize("status, headers", [(403, {}), (503, {"cf-mitigated": "challenge"})])
def test_a_refusal_of_the_archive_still_pauses_reddit(status, headers, tmp_path):
    calls = []

    def reader(argv, env, timeout):
        def transport(method, url, request_headers, request_body):
            calls.append(url)
            return status, headers, b"<html>Just a moment...</html>"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = entry.main(argv, entry.Context(environ={}, transport=transport, sleep=no_sleep))
        return code, out.getvalue().encode()

    result, code = gate_run(["reddit", "list", "python"], tmp_path, reader, [])
    assert code == 1 and result["error"]["code"] == "blocked"
    paused, _ = gate_run(["reddit", "read", "abc123"], tmp_path, reader, [])
    assert len(calls) == 1 and "paused until" in paused["error"]["message"]


@pytest.mark.parametrize("argv, flag", [
    (["reddit", "list", "python", "--sort", "top"], "--sort"),
    (["reddit", "list", "python", "--since", "2026-13-40"], "--since"),
    (["reddit", "list", "python", "--comments", "5"], "--comments"),
])
def test_flags_outside_the_table_are_refused_by_the_gate(argv, flag, tmp_path):
    result, code = gate_run(argv, tmp_path, InProcess(), [])
    assert code == 2 and result["error"]["code"] == "usage" and flag in result["error"]["message"]


def test_the_gate_passes_limit_and_since_to_the_reader(tmp_path):
    reader = InProcess((200, page()))
    result, code = gate_run(["reddit", "list", "python", "--limit", "3", "--since", "2026-12-01"], tmp_path,
                            reader, [])
    assert code == 0 and len(result["items"]) == 3 and result["input"]["since"] == "2026-12-01"


# --- fixes after the code review of 1.1 ---------------------------------------------------------------------

def readable(n):
    return [row for row in page()["data"] if row.get("id") in {i.removeprefix("t3_") for i in READABLE}][:n]


def test_a_short_page_with_nothing_removed_says_the_archive_had_only_that_many(capsys):
    _, result, _ = listing(capsys, body={"data": readable(3)})
    notes = " ".join(result["meta"]["notes"])
    assert "3 of 25" in notes and "archive has only 3 posts" in notes and "removed" not in notes


def test_the_note_counts_the_page_the_archive_really_sent(capsys):
    _, result, _ = listing(capsys, "--limit", "10")
    notes = " ".join(result["meta"]["notes"])
    assert "page of 20" in notes and "page of 100" not in notes


def test_a_full_page_with_since_says_older_posts_of_the_period_were_not_read(capsys):
    rows = [dict(readable(1)[0], id=f"1aa{n:04d}") for n in range(100)]
    _, result, _ = listing(capsys, "--since", "2026-12-01", body={"data": rows})
    assert any("older posts" in n and "--since" in n for n in result["meta"]["notes"])


def test_an_empty_list_with_since_says_the_archive_lags_about_a_day(capsys):
    # Without posts there is no newest date to show the delay, so the note says it (no second request for it).
    code, result, archive = listing(capsys, "--since", "2026-12-18", body={"data": []})
    assert code == 66 and len(archive.urls) == 1
    assert any("about a day" in n and "not be in it yet" in n for n in result["meta"]["notes"])


def test_an_empty_list_without_since_does_not_blame_the_delay(capsys):
    _, result, _ = listing(capsys, body={"data": []})
    assert not any("about a day" in n for n in result["meta"]["notes"])
