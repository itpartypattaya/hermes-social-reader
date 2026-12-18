"""Hardening before 1.0.0: clean text, the vxtwitter fallback, per-route status.

Requirements:
- Text from posts reaches the agent without invisible, bidirectional or control characters and without terminal
  escape sequences (hidden instructions, garbled terminals); newlines and tabs stay. A field longer than 8000
  characters (a comment: 6000) is cut, says so in the field, and the envelope notes it.
- When FxTwitter and X's embed endpoint both fail for one post (network, service error, rate limit), `x read`
  tries vxtwitter, which serves single posts only. A post that does not exist is not retried there, and threads and
  replies have no fallback. vxtwitter must return the requested post, and the request names this plugin.
- `meta.sources` says, per route and in the order tried, whether it answered (ok), failed (with the error code)
  or was skipped (source paused). `meta.partial` marks data that comes with failures. An action that reads one
  thing (a post, a thread, a story) never answers ok with nothing in it.
"""

import json

import pytest

from rsrc.channels.x import x_helpers
from socialreader import entry, gate

from test_gate import NOW, Reader, envelope, item, run


# --- 1. clean text ---------------------------------------------------------------------------

def test_invisible_bidi_and_control_characters_are_removed_everywhere_in_items(tmp_path):
    dirty = item(1, "a​b‮c⁦d﻿e­f x\x1b[31mred\x1b[0m t\x07\x00\x85\x9bu line1\r\nline2\tz")
    dirty["title"] = "ti‏tle"
    dirty["author"] = "au‪thor"
    dirty["raw"] = {"quoted": {"text": "q⁩q"}, "list": ["l‍i"], "n": 5}
    result, _ = run(["hn", "search", "q"], tmp_path, Reader((0, envelope("hn", "search", [dirty]))))
    got = result["items"][0]
    assert got["text"] == "abcdef xred tu line1\nline2\tz"
    assert (got["title"], got["author"]) == ("title", "author")
    assert got["raw"] == {"quoted": {"text": "qq"}, "list": ["li"], "n": 5}


def test_osc_escape_sequences_are_removed_whole(tmp_path):
    dirty = item(1, "see \x1b]8;;https://evil.example\x07link\x1b]8;;\x07 here")
    result, _ = run(["hn", "search", "q"], tmp_path, Reader((0, envelope("hn", "search", [dirty]))))
    assert result["items"][0]["text"] == "see link here"


def test_long_post_and_comment_fields_are_cut_and_say_so(tmp_path):
    post, comment = item(1, "p" * 9000), item(2, "c" * 7000)
    result, _ = run(["hn", "read", "1"], tmp_path, Reader((0, envelope("hn", "read", [post, comment]))))
    first, second = (i["text"] for i in result["items"])
    assert first.startswith("p" * 8000) and "cut" in first[8000:] and len(first) < 8100
    assert second.startswith("c" * 6000) and "cut" in second[6000:] and len(second) < 6100
    assert any("cut" in note for note in result["meta"]["notes"])


def test_clean_short_text_is_left_alone(tmp_path):
    clean = item(1, "Привет, мир — 你好 🌍\nnext line")
    result, _ = run(["hn", "search", "q"], tmp_path, Reader((0, envelope("hn", "search", [clean]))))
    assert result["items"][0]["text"] == clean["text"]
    assert not any("cut" in note for note in result["meta"]["notes"])


# --- 2. vxtwitter ----------------------------------------------------------------------------

VX_POST = {"tweetID": "20", "text": "just setting up my twttr", "user_screen_name": "jack", "user_name": "jack",
           "date_epoch": 1142974214, "likes": 10, "retweets": 2, "replies": 3, "conversationID": "20",
           "replyingToID": None, "replyingTo": None, "qrt": None, "article": None, "pollData": None,
           "media_extended": [], "tweetURL": "https://twitter.com/jack/status/20"}


class Web:
    """Answers by host: each value is a list of (status, body) or an exception, used in turn (last repeats)."""

    def __init__(self, **hosts):
        self.hosts = {k.replace("_", "."): list(v) for k, v in hosts.items()}
        self.calls = []

    def __call__(self, method, url, headers, body):
        host = url.split("/")[2]
        self.calls.append((host, url, dict(headers or {})))
        answers = self.hosts.get(host)
        if not answers:
            raise AssertionError(f"unexpected request to {host}")
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        status, data = answer
        return status, data if isinstance(data, bytes) else json.dumps(data).encode()

    def hits(self, host):
        return [c for c in self.calls if c[0] == host]


def read_x(argv, web, capsys):
    code = entry.main(["x", *argv], entry.Context(environ={}, transport=web, sleep=lambda s: None))
    return code, json.loads(capsys.readouterr().out)


DOWN = OSError("connection refused")


def test_x_read_falls_back_to_vxtwitter_when_fxtwitter_and_syndication_fail(capsys):
    web = Web(api_fxtwitter_com=[DOWN], cdn_syndication_twimg_com=[DOWN], api_vxtwitter_com=[(200, VX_POST)])
    code, result = read_x(["read", "20"], web, capsys)
    assert code == 0 and result["ok"]
    got = result["items"][0]
    assert (got["id"], got["author"], got["text"], got["source"]) == ("20", "jack", "just setting up my twttr",
                                                                      "vxtwitter")
    assert got["url"] == "https://x.com/jack/status/20" and got["published_at"] == "2006-03-21T20:50:14Z"
    assert [a["backend"] for a in result["meta"]["attempts"]][-1] == "vxtwitter"


def test_x_read_uses_vxtwitter_after_a_rate_limit(capsys):
    web = Web(api_fxtwitter_com=[(429, b"")], api_vxtwitter_com=[(200, VX_POST)])
    code, result = read_x(["read", "20"], web, capsys)
    assert code == 0 and result["items"][0]["source"] == "vxtwitter"


def test_a_post_that_does_not_exist_is_not_retried_on_vxtwitter(capsys):
    web = Web(api_fxtwitter_com=[(404, b"{}")], cdn_syndication_twimg_com=[(404, b"{}")],
              api_vxtwitter_com=[(200, VX_POST)])
    code, result = read_x(["read", "21"], web, capsys)
    assert result["error"]["code"] == "not_found"
    assert web.hits("api.vxtwitter.com") == []


def test_vxtwitter_must_return_the_requested_post(capsys):
    other = {**VX_POST, "tweetID": "99"}
    web = Web(api_fxtwitter_com=[DOWN], cdn_syndication_twimg_com=[DOWN], api_vxtwitter_com=[(200, other)])
    code, result = read_x(["read", "20"], web, capsys)
    assert result["items"] == [] and code == 1


def test_vxtwitter_html_answer_is_a_failure_not_a_post(capsys):
    web = Web(api_fxtwitter_com=[DOWN], cdn_syndication_twimg_com=[DOWN],
              api_vxtwitter_com=[(403, b"<!DOCTYPE html><html>blocked</html>")])
    code, result = read_x(["read", "20"], web, capsys)
    assert result["items"] == [] and code == 1


def test_vxtwitter_request_names_this_plugin(capsys):
    web = Web(api_fxtwitter_com=[DOWN], cdn_syndication_twimg_com=[DOWN], api_vxtwitter_com=[(200, VX_POST)])
    read_x(["read", "20"], web, capsys)
    (_, url, headers), = web.hits("api.vxtwitter.com")
    assert url.endswith("/status/20")
    assert {k.lower(): v for k, v in headers.items()}["user-agent"] == x_helpers.USER_AGENT


@pytest.mark.parametrize("action", [["thread", "20"], ["replies", "20"]])
def test_threads_and_replies_have_no_vxtwitter_fallback(action, capsys):
    web = Web(api_fxtwitter_com=[DOWN], cdn_syndication_twimg_com=[DOWN], api_vxtwitter_com=[(200, VX_POST)])
    read_x(action, web, capsys)
    assert web.hits("api.vxtwitter.com") == []


# --- 3. status per route ---------------------------------------------------------------------

def attempt(backend, outcome, ms):
    return {"backend": backend, "outcome": outcome, "requests": 1, "ms": ms}


def test_sources_list_each_route_in_the_order_tried(tmp_path):
    answer = envelope("x", "read", [item(20)], attempts=[attempt("fxtwitter", "network_error", 5),
                                                         attempt("vxtwitter", "ok", 7)])
    result, _ = run(["x", "read", "20"], tmp_path, Reader((0, answer)))
    sources = result["meta"]["sources"]
    assert list(sources) == ["fxtwitter", "vxtwitter"]
    assert sources["fxtwitter"] == {"status": "failed", "ms": 5, "error_code": "network_error", "tries": 1}
    assert sources["vxtwitter"] == {"status": "ok", "ms": 7, "error_code": None, "tries": 1}


def test_a_paused_source_is_listed_as_skipped(tmp_path):
    run(["x", "read", "20"], tmp_path, Reader((1, envelope("x", "read", code="rate_limited",
                                                         attempts=[attempt("fxtwitter", "rate_limited", 3)]))))
    result, code = run(["x", "read", "21"], tmp_path, Reader())
    assert code == 1 and result["meta"]["sources"] == {"fxtwitter": {"status": "skipped", "ms": None,
                                                                      "error_code": "rate_limited", "tries": 0}}


def test_a_retried_arctic_shift_read_counts_both_tries(tmp_path):
    timeout = "Arctic Shift returned HTTP 422 for comments/tree (Timeout. Maybe slow down a bit)"
    reader = Reader((1, envelope("reddit", "read", code="upstream_error", message=timeout,
                                 attempts=[attempt("arctic-shift", "upstream_error", 900)])),
                    (0, envelope("reddit", "read", [item(1)], attempts=[attempt("arctic-shift", "ok", 400)])))
    result, _ = run(["reddit", "read", "abc123"], tmp_path, reader)
    assert result["meta"]["sources"]["arctic-shift"] == {"status": "ok", "ms": 1300, "error_code": None, "tries": 2}


@pytest.mark.parametrize("answer,partial", [
    (envelope("x", "read", [item(1)], code="rate_limited"), True),
    (envelope("x", "read", [item(1)], failed=[{"input": "2", "code": "not_found", "message": "gone"}]), True),
    (envelope("x", "read", [item(1)], truncated="request_cap"), True),
    (envelope("x", "read", [item(1)]), False),
])
def test_partial_marks_data_that_comes_with_failures(tmp_path, answer, partial):
    result, _ = run(["x", "read", "1", "2"], tmp_path, Reader((1 if answer["error"] else 0, answer)))
    assert result["meta"]["partial"] is partial


@pytest.mark.parametrize("argv", [["x", "read", "20"], ["x", "thread", "20"], ["hn", "read", "1"],
                                  ["reddit", "read", "abc123"],
                                  ["linkedin", "read", "https://www.linkedin.com/posts/a-activity-7000000000000000000-x"]])
def test_a_read_of_one_thing_never_answers_ok_with_nothing(tmp_path, argv):
    result, code = run(argv, tmp_path, Reader((66, envelope(argv[0], argv[1]))))
    assert result["ok"] is False and result["error"]["code"] == "upstream_error" and code == 1


@pytest.mark.parametrize("argv", [["hn", "search", "q"], ["x", "replies", "20"], ["appstore", "read", "1"]])
def test_an_empty_search_or_list_stays_nothing_found(tmp_path, argv):
    result, code = run(argv, tmp_path, Reader((66, envelope(argv[0], argv[1]))))
    assert result["ok"] is True and code == 66


def test_now_is_fixed_for_these_tests():
    assert NOW > 0 and gate.NAME == "hermes-social-reader"
