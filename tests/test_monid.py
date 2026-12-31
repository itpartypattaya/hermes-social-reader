"""Monid, the optional second source on the user's own key: money, the key, pauses and time.

Requirements, in the user's terms:
- The plugin never spends money. It asks only the ten free tools, with a price limit of 0 in every request. If a run
  cost anything all the same, its data is not shown, the user is told, and Monid is not asked again (not after a
  restart, not a year later) until the user runs `doctor --reset`. If Monid stops saying what a run cost, it is not
  asked for a day.
- One request is one try, and it goes to one host: no repeats, no redirects.
- The key reaches only the actions that need Monid, and never an answer, a file or `doctor`, even when the server
  sends it back.
- Without a key everything works as before; an action that needs Monid says how to get a key and where to put it.
- Each refusal of Monid gets its own explanation and code; only a used-up limit, a charge and a changed format pause it.
- A pause of Monid stops Monid only, a pause of the Reddit archive stops the archive only.
- The whole answer comes within `timeout_seconds`, and what was read before the time ran out is kept.
"""

import http.server
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
from pathlib import Path

import pytest

from monid_fakes import (ARCHIVE_LIMIT, KEY, NOW, Archive, Clock, Machine, Monid, down, limit, load, nothing, ok, output,
                         refusal, run_of)
from rsrc.channels.x import x_helpers
from socialreader import entry, gate, monid

VIDEO = output("tiktok_video")["url"]
SEARCH = ("reddit", "search", "example words")
YEAR = 366 * 86400


@pytest.fixture
def pc(tmp_path):
    return Machine(tmp_path / "hermes")


# --- no money ------------------------------------------------------------------------------------------

def test_every_action_asks_only_free_tools_with_a_price_limit_of_zero(pc):
    calls = []
    for argv, answers, archive in (
            (SEARCH, [ok("reddit_search")], None),
            (("reddit", "list", "ExampleTown"), [ok("reddit_list")], down()),
            (("reddit", "read", output("reddit_comments_1")["postId"], "--comments", "50"),
             [ok("reddit_post", id=output("reddit_comments_1")["postId"]), ok("reddit_comments_1"), ok("reddit_comments_2")],
             down()),
            (("tiktok", "search", "example words"), [ok("tiktok_search")], None),
            (("tiktok", "list", output("tiktok_videos")["handle"]), [ok("tiktok_videos")], None),
            (("tiktok", "read", VIDEO), [ok("tiktok_video"), ok("tiktok_comments")], None),
            (("tiktok", "transcript", f"https://www.tiktok.com/@example/video/{output('tiktok_transcript')['videoId']}"),
             [ok("tiktok_transcript")], None),
            (("youtube", "transcript", "EXAMPLEvid0"), [ok("youtube_transcript")], None)):
        server = Monid(*answers)
        result, code = pc.call(*argv, monid=server, archive=archive)
        assert code == 0, result["error"]
        calls += server.calls
    assert {c["body"]["endpoint"] for c in calls} == {
        "/free/reddit/search", "/free/reddit/subreddit-posts", "/free/reddit/post", "/free/reddit/comments",
        "/free/tiktok/search", "/free/tiktok/videos", "/free/tiktok/video", "/free/tiktok/comments",
        "/free/tiktok/transcript", "/free/youtube/transcript"} == monid.PATHS
    for call in calls:
        assert (call["method"], call["url"]) == ("POST", "https://api.monid.ai/v1/run")
        assert call["body"]["maxCost"] == 0 and type(call["body"]["maxCost"]) is int
        assert call["body"]["provider"] == "sft"
        assert call["headers"]["User-Agent"] == x_helpers.USER_AGENT
        assert call["headers"]["Authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("path", ["/reddit/search", "/free/instagram/post", "/free/../reddit/search"])
def test_a_tool_outside_the_table_is_never_asked(path):
    server = Monid(ok("reddit_search"))
    session = monid.Session(entry.Context(environ={"MONID_API_KEY": KEY}, monid=server))
    with pytest.raises(ValueError):
        session.run(path, {}, lambda out: out)
    assert server.calls == []


def test_a_charge_hides_the_data_and_stops_monid_until_the_users_reset(pc):
    result, code = pc.call(*SEARCH, monid=Monid(run_of(output("reddit_search"), cost={"value": 0.00015, "currency": "USD"})))
    assert code == 2 and result["error"]["code"] == "config" and "cost money" in result["error"]["message"]
    assert result["items"] == []
    pc.now = NOW + YEAR
    result, code = pc.call(*SEARCH)  # a new process a year later: no request
    assert code == 2 and result["error"]["code"] == "config"
    assert "doctor --reset" in result["error"]["message"] and "ends by itself" not in result["error"]["message"]
    gate.doctor(["--reset"], pc.environ, clock=lambda: pc.now)
    _, code = pc.call(*SEARCH, monid=Monid(ok("reddit_search")))
    assert code == 0


def test_a_charge_in_the_middle_keeps_what_was_read_before(pc):
    post_id = output("reddit_comments_1")["postId"]
    result, code = pc.call("reddit", "read", post_id, archive=down(),
                           monid=Monid(ok("reddit_post", id=post_id), ok("reddit_comments_1"),
                                       run_of(output("reddit_comments_2"), cost={"value": 1, "currency": "USD"})))
    assert len(result["items"]) == 26 and result["meta"]["partial"] and result["meta"]["failed"][0]["code"] == "config"
    assert code == 2 and result["error"]["code"] == "config" and "cost money" in result["error"]["message"]
    assert pc.stops()["monid"]["code"] == "charged"


@pytest.mark.parametrize("argv, answers, archive", [
    (("tiktok", "read", VIDEO), [ok("tiktok_video"), run_of(output("tiktok_comments"), cost={"value": 1})], None),
    (("reddit", "list", "ExampleTown"), [run_of(output("reddit_list"), cost={"value": 1})],
     Archive({"posts/search": (200, {"data": []})}))])
def test_a_charge_is_never_shown_as_a_success(pc, argv, answers, archive):
    result, code = pc.call(*argv, monid=Monid(*answers), archive=archive)
    assert code == 2 and not result["ok"] and "cost money" in result["error"]["message"]


@pytest.mark.parametrize("late", [limit("87"), run_of(output("reddit_search"), cost=None), ok("reddit_search")])
def test_a_call_that_ran_meanwhile_does_not_lift_the_stop_after_a_charge(pc, late):
    charged = run_of(output("reddit_search"), cost={"value": 1, "currency": "USD"})

    class Meanwhile(Monid):  # while this call waits for its answer, another one is charged
        def __call__(self, *args):
            pc.call(*SEARCH, monid=Monid(charged))
            return super().__call__(*args)
    pc.call(*SEARCH, monid=Meanwhile(late))
    assert pc.stops()["monid"]["code"] == "charged"
    pc.now += YEAR
    result, code = pc.call(*SEARCH)
    assert code == 2 and "doctor --reset" in result["error"]["message"]


def test_an_ended_pause_is_lifted_without_touching_a_new_one(pc):
    store = gate.Store(pc.environ, lambda: pc.now)
    store.update("monid", {"until": NOW + 500, "code": "charged", "since": NOW})
    store.update("monid", None)  # from a call that saw the older pause, already over
    assert pc.stops()["monid"]["until"] == NOW + 500
    pc.now = NOW + 501
    store.update("monid", None)
    assert pc.stops() == {}


@pytest.mark.parametrize("cost", [None, {}, {"value": None}, {"value": "0"}, {"value": False}, {"value": float("nan")}, 0])
def test_a_finished_run_that_does_not_say_its_cost_pauses_monid_for_a_day(pc, cost):
    result, code = pc.call(*SEARCH, monid=Monid(run_of(output("reddit_search"), cost=cost)))
    assert code == 1 and result["error"]["code"] == "upstream_error" and "format" in result["error"]["message"]
    assert result["items"] == [] and pc.stops()["monid"]["until"] == NOW + 86400


def test_a_run_without_the_cost_field_pauses_too(pc):
    answer = load("reddit_search")
    del answer["cost"]
    _, code = pc.call(*SEARCH, monid=Monid((200, {}, answer)))
    assert code == 1 and "monid" in pc.stops()


def test_an_empty_search_that_cost_money_stops_monid_too(pc):
    status, headers, answer = nothing()
    result, code = pc.call(*SEARCH, monid=Monid((status, headers, {**answer, "cost": {"value": 2, "currency": "USD"}})))
    assert code == 2 and pc.stops()["monid"]["code"] == "charged"


# --- what Monid answers --------------------------------------------------------------------------------

def inside(status):
    """A finished run whose source answered with this HTTP status."""
    return status, {}, {**load("nothing_found"), "providerResponse": {"httpStatus": status, "error": {"x": "source text"}}}


UNFINISHED = {k: v for k, v in load("nothing_found").items() if k not in ("cost", "providerResponse")}


@pytest.mark.parametrize("answer, code, words, pause", [
    (limit("87"), "rate_limited", "free limit", 87),
    (limit(None), "rate_limited", "free limit", 3600),
    (limit("soon"), "rate_limited", "free limit", 3600),
    (limit("999999"), "rate_limited", "free limit", 25 * 3600),
    (limit("0"), "rate_limited", "free limit", 60),
    (inside(429), "upstream_error", "overloaded", None),
    (inside(500), "upstream_error", "did not finish", None),
    (run_of(output("reddit_search"), outcome="FAILED"), "upstream_error", "did not finish", None),
    (run_of({**output("reddit_search"), "query": "someone else's words"}), "upstream_error", "not what was asked", None),
    ((400, {}, load("invalid_400")), "usage", "does not accept", None),
    (refusal(400, "MAX_COST_EXCEEDED"), "upstream_error", "no longer free", None),
    (refusal(401), "config", "MONID_API_KEY", None),
    (refusal(402), "config", "refused this key", None),
    (refusal(403), "config", "runs:create", None),
    (refusal(404), "upstream_error", "removed", None),
    (refusal(410, "ENDPOINT_RETIRED"), "upstream_error", "removed", None),
    ((202, {}, {**UNFINISHED, "status": "RUNNING"}), "upstream_error", "did not finish", None),
    ((408, {}, {**UNFINISHED, "status": "TIMED_OUT"}), "upstream_error", "did not finish", None),
    ((200, {}, {**UNFINISHED, "status": "BLOCKED"}), "upstream_error", "did not finish", None),
    (refusal(503), "upstream_error", "not working now", None),
    ((500, {}, b"<html>oops</html>"), "upstream_error", "not working now", None),
    ((200, {}, b"not json"), "upstream_error", "not working now", None),
    ((200, {}, b""), "upstream_error", "not working now", None),
    ((302, {"Location": "https://example.org/"}, b""), "upstream_error", "not working now", None),
    (urllib.error.URLError(ConnectionRefusedError("no")), "network_error", "could not be reached", None),
    (urllib.error.URLError(TimeoutError("slow")), "timeout", "did not answer", None),
    (TimeoutError("slow"), "timeout", "did not answer", None),
    (run_of(None), "upstream_error", "did not finish", None),
    (run_of({"query": "example words"}), "upstream_error", "format", None),
])
def test_each_refusal_has_its_own_code_words_and_pause(pc, answer, code, words, pause):
    server = Monid(answer)
    result, exit_code = pc.call(*SEARCH, monid=server)
    assert result["error"]["code"] == code and words in result["error"]["message"]
    assert "server text" not in json.dumps(result) and "source text" not in json.dumps(result)
    assert exit_code == (2 if code in ("usage", "config") else 1)
    assert len(server.calls) == 1  # one request, one try
    assert [a["outcome"] for a in result["meta"]["attempts"]] == [code]
    assert pc.stops().get("monid", {}).get("until") == (NOW + pause if pause else None)


def test_nothing_found_is_an_answer_for_a_search_and_a_failure_for_one_thing(pc):
    result, code = pc.call(*SEARCH, monid=Monid(nothing()))
    assert code == 66 and result["ok"] and result["items"] == []
    result, code = pc.call("tiktok", "search", "example", monid=Monid(nothing()))
    assert code == 66 and result["ok"]
    for argv in (("tiktok", "read", VIDEO), ("tiktok", "list", "example")):
        result, code = pc.call(*argv, monid=Monid(nothing()))
        assert code == 1 and result["error"]["code"] == "not_found"
        assert "sometimes wrong" in result["error"]["message"] and "deleted" not in result["error"]["message"]
    for argv in (("tiktok", "transcript", VIDEO), ("youtube", "transcript", "EXAMPLEvid0")):
        result, code = pc.call(*argv, monid=Monid(nothing()))
        assert code == 1 and result["error"]["code"] == "not_found" and "no subtitles" in result["error"]["message"]
    assert pc.stops() == {}


# --- the key -------------------------------------------------------------------------------------------

def test_the_key_reaches_only_the_actions_that_can_ask_monid(pc):
    pc.key = f" {KEY} "  # as people paste it
    pc.call(*SEARCH, monid=Monid(ok("reddit_search")))
    assert pc.reader_envs[0]["MONID_API_KEY"] == KEY
    seen = {}

    def reader(argv, env, timeout):
        seen[tuple(argv[:2])] = "MONID_API_KEY" in env
        return 1, b""
    for (channel, action), (positionals, _) in gate.ACTIONS.items():
        gate.run_action([channel, action, "--", *("python" for _ in positionals)], pc.environ, reader=reader,
                        clock=lambda: NOW, sleep=lambda s: None)
    with_key = {action for action, has in seen.items() if has}
    assert with_key == {("reddit", "read"), ("reddit", "list"), ("reddit", "search"), ("tiktok", "search"),
                        ("tiktok", "list"), ("tiktok", "read"), ("tiktok", "transcript"), ("youtube", "transcript")}


@pytest.mark.parametrize("key, setting, words", [
    (None, True, "monid.ai"), ("", True, "restart Hermes"), ("   ", True, "MONID_API_KEY"),
    (KEY, False, "turned off"), ("ключ", True, "characters"), ("two words", True, "characters"),
    (KEY + "\nX-Evil: 1", True, "characters"),
])
def test_without_a_usable_key_a_monid_action_says_what_to_do_and_asks_nothing(pc, key, setting, words):
    pc.key = key
    pc.settings(monid=setting)
    for argv in (SEARCH, ("tiktok", "read", VIDEO), ("youtube", "transcript", "EXAMPLEvid0")):
        result, code = pc.call(*argv)
        assert code == 2 and result["error"]["code"] == "config" and words in result["error"]["message"]
    assert pc.reader_envs == []


def test_a_wrong_type_of_the_setting_stops_the_call_instead_of_asking_monid(pc):
    pc.settings(monid="no")
    result, code = pc.call(*SEARCH)
    assert code == 2 and "monid" in result["error"]["message"] and pc.reader_envs == []


@pytest.mark.parametrize("key, setting", [(None, True), (KEY, False)])
def test_without_monid_reddit_answers_as_before(pc, key, setting):
    pc.key = key
    pc.settings(monid=setting)
    result, code = pc.call("reddit", "read", "abc123", archive=down())
    assert code == 1 and result["error"]["code"] == "upstream_error" and "archive" in result["error"]["message"]
    assert list(result["meta"]["sources"]) == ["arctic-shift"] and "monid" not in json.dumps(result).lower()
    assert "MONID_API_KEY" not in pc.reader_envs[0]


def test_a_key_sent_back_by_the_server_shows_up_nowhere(pc, capsys):
    status, _, answer = refusal(401)
    echo = (status, {"x-echo": KEY}, {**answer, "message": f"bad key {KEY}", "hints": {"curl": f"Bearer {KEY}"}})
    posts = [{**p, "debug": KEY, "text": f"text {KEY} text " + "word " * 180} for p in output("reddit_search")["posts"]]
    broken = run_of({**output("reddit_search"), "posts": posts},
                    hints={"again": f"curl -H 'Authorization: Bearer {KEY}'"}, tenantId=KEY)
    printed, files = "", []
    _, retry, body = limit("87")
    for server in (Monid(echo), Monid(urllib.error.URLError(f"cannot send {KEY}")), Monid(broken),
                   Monid((429, {**retry, "x": KEY}, {**body, "message": KEY}))):
        result, _ = pc.call(*SEARCH, monid=server)
        printed += json.dumps(result)
        files += [p.read_text(encoding="utf-8") for p in pc.home.rglob("*") if p.is_file()]
    printed += json.dumps(gate.doctor([], pc.environ, clock=lambda: NOW))
    out = capsys.readouterr()
    assert len(files) >= 3  # the long answer as text and as JSON, and the pause
    assert KEY not in printed + out.out + out.err + "".join(files)


def test_doctor_says_whether_a_key_is_set(pc):
    assert gate.doctor([], pc.environ, clock=lambda: NOW)[0]["monid_key"] == "set"
    pc.key = None
    report, code = gate.doctor([], pc.environ, clock=lambda: NOW)
    assert code == 0 and report["monid_key"].startswith("not set")


# --- pauses, call after call on one state file ---------------------------------------------------------

def test_a_used_up_limit_pauses_monid_only_and_ends_by_itself(pc):
    pc.call(*SEARCH, monid=Monid(limit("87")))
    pc.now = NOW + 86
    for argv in (SEARCH, ("tiktok", "read", VIDEO), ("youtube", "transcript", "EXAMPLEvid0")):
        result, code = pc.call(*argv)
        assert code == 1 and result["error"]["code"] == "rate_limited" and "paused until" in result["error"]["message"]
        assert result["meta"]["sources"]["monid"] == {"status": "skipped", "ms": None, "error_code": "rate_limited", "tries": 0}
    archive = Archive({"posts/search": (200, {"data": []})})
    result, code = pc.call("reddit", "list", "ExampleTown", archive=archive)  # the archive still works
    assert code == 66 and archive.paths == ["posts/search"]
    assert result["meta"]["sources"]["monid"]["status"] == "skipped"
    pc.now = NOW + 88
    _, code = pc.call(*SEARCH, monid=Monid(ok("reddit_search")))
    assert code == 0 and "monid" not in pc.stops()


def test_an_archive_refusal_pauses_the_archive_though_monid_saved_the_answer(pc):
    result, code = pc.call("reddit", "list", "ExampleTown", archive=down(ARCHIVE_LIMIT), monid=Monid(ok("reddit_list")))
    assert code == 0 and result["items"] and set(pc.stops()) == {"reddit"}
    archive = Archive()  # any request to it fails the test
    result, code = pc.call("reddit", "list", "ExampleTown", archive=archive, monid=Monid(ok("reddit_list")))
    assert code == 0 and archive.paths == []
    assert result["meta"]["sources"]["arctic-shift"]["status"] == "skipped"
    assert result["meta"]["sources"]["monid"]["status"] == "ok"
    result, code = pc.call(*SEARCH, monid=Monid(ok("reddit_search")))  # the archive's pause is not search's
    assert code == 0
    pc.now = NOW + 6 * 3600 + 1
    archive = Archive({"posts/search": (200, {"data": []})})
    pc.call("reddit", "list", "ExampleTown", archive=archive, monid=Monid(ok("reddit_list")))
    assert archive.paths == ["posts/search"] and "reddit" not in pc.stops()


def test_an_archive_that_is_only_down_is_not_paused(pc):
    pc.call("reddit", "list", "ExampleTown", archive=down(), monid=Monid(ok("reddit_list")))
    assert pc.stops() == {}


def test_both_paused_is_one_refusal_with_both_times_and_no_request(pc):
    result, code = pc.call("reddit", "read", "abc123", archive=down(ARCHIVE_LIMIT), monid=Monid(limit("7200")))
    assert code == 1 and set(pc.stops()) == {"reddit", "monid"}
    result, code = pc.call("reddit", "read", "abc123")
    assert code == 1 and result["error"]["code"] == "rate_limited"
    assert gate._iso(NOW + 6 * 3600) in result["error"]["message"] and gate._iso(NOW + 7200) in result["error"]["message"]
    assert {k: (v["status"], v["tries"]) for k, v in result["meta"]["sources"].items()} == {
        "arctic-shift": ("skipped", 0), "monid": ("skipped", 0)}


def test_a_paused_archive_and_a_charged_monid_name_the_charge(pc):
    pc.call("reddit", "read", "abc123", archive=down(ARCHIVE_LIMIT),
            monid=Monid(run_of(output("reddit_post"), cost={"value": 1})))
    result, code = pc.call("reddit", "read", "abc123")
    assert code == 2 and result["error"]["code"] == "config" and "doctor --reset" in result["error"]["message"]


def test_a_key_that_cannot_be_used_is_said_when_reddit_is_read_without_it(pc):
    pc.key = "two words"
    result, code = pc.call("reddit", "read", "abc123", archive=down())
    assert code == 1 and any("MONID_API_KEY" in note for note in result["meta"]["notes"])


def test_an_archive_refusal_is_remembered_when_no_time_was_left_for_monid(pc):
    clock = Clock()
    pc.settings(timeout_seconds=30)

    class Slow(Archive):
        def __call__(self, *args):
            clock.now += 15
            return super().__call__(*args)
    result, code = pc.call("reddit", "list", "ExampleTown", archive=Slow({"posts/search": ARCHIVE_LIMIT}), clock=clock)
    assert code == 1 and result["error"]["code"] == "timeout" and set(pc.stops()) == {"reddit"}
    assert result["meta"]["sources"]["monid"] == {"status": "failed", "ms": 0, "error_code": "timeout", "tries": 0}


def test_a_paused_archive_without_monid_is_refused_as_before(pc):
    pc.key = None
    pc.call("reddit", "read", "abc123", archive=down(ARCHIVE_LIMIT))
    result, code = pc.call("reddit", "read", "abc123")
    assert code == 1 and result["error"]["code"] == "rate_limited" and list(result["meta"]["sources"]) == ["arctic-shift"]


def test_a_youtube_pause_does_not_stop_transcripts_and_a_channel_turned_off_does(pc):
    folder = pc.home / "cache" / gate.NAME
    folder.mkdir(parents=True)
    old = {"stops": {"youtube": {"until": NOW + 999, "code": "rate_limited", "since": NOW}}}  # as 1.6.1 wrote it
    (folder / "state.json").write_text(json.dumps(old), encoding="utf-8")
    _, code = pc.call("youtube", "transcript", "EXAMPLEvid0", monid=Monid(ok("youtube_transcript")))
    assert code == 0 and "youtube" in pc.stops()
    pc.settings(channels_off=["youtube", "tiktok", "reddit"])
    for argv in (SEARCH, ("tiktok", "read", VIDEO), ("youtube", "transcript", "EXAMPLEvid0")):
        result, code = pc.call(*argv)
        assert code == 2 and "turned off" in result["error"]["message"]


def test_an_unreadable_state_file_stops_monid_too(pc):
    folder = pc.home / "cache" / gate.NAME
    folder.mkdir(parents=True)
    (folder / "state.json").write_text("{", encoding="utf-8")
    result, code = pc.call(*SEARCH)
    assert code == 2 and "doctor --reset" in result["error"]["message"]


def test_a_pause_that_cannot_be_saved_is_said_and_costs_no_data(pc, monkeypatch):
    def full(self, state):
        raise OSError("disk full")
    monkeypatch.setattr(gate.Store, "save", full)
    result, code = pc.call("reddit", "list", "ExampleTown", archive=down(ARCHIVE_LIMIT), monid=Monid(ok("reddit_list")))
    assert code == 0 and result["items"] and any("not saved" in note for note in result["meta"]["notes"])


# --- time ----------------------------------------------------------------------------------------------

def test_the_reader_gets_the_time_limit_less_a_reserve(pc):
    pc.settings(timeout_seconds=60)
    pc.call(*SEARCH, monid=Monid(ok("reddit_search")))
    assert float(pc.reader_envs[0]["SOCIAL_READER_SECONDS"]) == 50


def test_a_request_waits_45_seconds_or_what_is_left_and_none_starts_in_the_last_ten(pc):
    clock, post_id = Clock(), output("reddit_comments_1")["postId"]
    pc.settings(timeout_seconds=100)  # the reader has 90
    server = Monid((40, ok("reddit_post", id=post_id)), (41, ok("reddit_comments_1")), clock=clock)
    result, code = pc.call("reddit", "read", post_id, archive=down(), monid=server, clock=clock)
    assert [c["timeout"] for c in server.calls] == [45, 45]
    assert code == 0 and len(result["items"]) == 26  # 9 s were left: no third request, what was read is kept
    assert result["meta"]["failed"][0]["code"] == "timeout" and result["meta"]["partial"]
    assert result["meta"]["truncated"] == "comments"


def test_a_page_that_runs_out_of_time_does_not_lose_the_pages_before_it(pc):
    clock, post_id = Clock(), output("reddit_comments_1")["postId"]
    pc.settings(timeout_seconds=60)
    server = Monid((10, ok("reddit_post", id=post_id)), (10, ok("reddit_comments_1")), (99, ok("reddit_comments_2")), clock=clock)
    result, code = pc.call("reddit", "read", post_id, archive=down(), monid=server, clock=clock)
    assert server.calls[2]["timeout"] == 30
    assert code == 0 and len(result["items"]) == 26 and result["meta"]["failed"][0]["code"] == "timeout"


def test_a_slow_archive_is_not_waited_for_when_monid_can_answer(pc):
    slow = (422, {"data": None, "error": "Timeout. Maybe slow down a bit"})
    archive = Archive({"posts/search": slow})
    result, code = pc.call("reddit", "list", "ExampleTown", archive=archive, monid=Monid(ok("reddit_list")),
                           sleep=lambda s: pytest.fail("slept"))
    assert code == 0 and archive.paths == ["posts/search"]


class SlowServer(http.server.BaseHTTPRequestHandler):
    answers, asked, other = [], [], ""

    def do_GET(self):
        type(self).asked.append((self.path, self.headers.get("Authorization")))
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        type(self).asked.append((self.path, self.headers.get("Authorization")))
        self.rfile.read(int(self.headers["Content-Length"]))
        seconds, status, body = type(self).answers.pop(0)
        time.sleep(seconds)
        try:
            self.send_response(status)
            self.send_header("Location", type(self).other)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the reader stopped waiting

    def log_message(self, *args):
        pass


CHILD = """
import sys
sys.path[:0] = {paths!r}
from socialreader import entry, monid
monid.RUN_URL = {url!r}
monid.LEAST_SECONDS = 1
sys.exit(entry.main(sys.argv[1:], entry.Context(transport=lambda *a: (500, b""))))
"""


@pytest.fixture
def server():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowServer)
    SlowServer.asked, SlowServer.other = [], f"http://127.0.0.1:{httpd.server_port}/elsewhere"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd, f"http://127.0.0.1:{httpd.server_port}/v1/run"
    httpd.shutdown()
    httpd.server_close()


def test_a_real_slow_reader_process_answers_in_time_and_keeps_what_it_read(pc, server):
    _, url = server
    post_id = output("reddit_comments_1")["postId"]
    SlowServer.answers = [(0, 200, json.dumps(ok("reddit_post", id=post_id)[2]).encode()),
                          (0, 200, json.dumps(ok("reddit_comments_1")[2]).encode()), (30, 200, b"{}")]
    pc.settings(timeout_seconds=20)
    paths = [str(gate.VENDOR), str(gate.SCRIPTS)]
    took = []

    def reader(argv, env, timeout):
        begun = time.monotonic()
        done = subprocess.run([sys.executable, "-I", "-B", "-c", CHILD.format(paths=paths, url=url), *argv], env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=False)
        took.append(time.monotonic() - begun)
        return done.returncode, done.stdout

    environ = {**{k: v for k, v in os.environ.items() if k in gate.PASSED_ENV}, **pc.environ}
    result, code = gate.run_action(["reddit", "read", post_id], environ, reader=reader, clock=lambda: NOW)
    whole = json.loads(Path(result["meta"]["output_file"]).read_text(encoding="utf-8"))
    assert code == 0, whole["error"]
    assert len(whole["items"]) == 26 and whole["meta"]["failed"][0]["code"] == "timeout"
    assert took[0] < 20


def test_a_redirect_is_not_followed_so_the_key_stays_with_one_host(server, monkeypatch):
    _, url = server
    monkeypatch.setattr(monid, "RUN_URL", url)
    SlowServer.answers = [(0, 302, b"")]
    session = monid.Session(entry.Context(environ={"MONID_API_KEY": KEY}))
    with pytest.raises(monid.Failed) as failure:
        session.run("/free/reddit/search", {}, lambda out: out)
    assert failure.value.code == "upstream_error" and SlowServer.asked == [("/v1/run", f"Bearer {KEY}")]
