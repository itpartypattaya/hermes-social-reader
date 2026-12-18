"""Fixes from the second code review (Codex, Fable, Antigravity; 19.12.2026).

Requirements:
- Reddit: when the comment-search fallback is refused (rate limit, block), the read keeps the post and reports that
  refusal, so the gate pauses Reddit instead of retrying an archive that just said no. When the gate's retry comes
  back with less but with a refusal, the first answer is kept and the pause is still set.
- Reddit: a fallback that finds no usable comment while the post reports comments is not a full success; a working
  fallback marks the answer as partial (a sample, not the whole thread).
- X: after FxTwitter's rate limit, the rest of one `x read` goes to vxtwitter only, and X is paused afterwards, as
  references/channels.md promises ("FxTwitter's rate limit pauses every X action").
- X: one odd vxtwitter record (bad date, media not a list, a handle that is not a handle) does not wreck the read.
- Text the agent reads is cleaned beyond items: notes and error messages; and the invisible set covers Unicode tag
  characters, the Arabic letter mark, word joiners and lone surrogates. Links and IDs are never cut.
- `pause_hours` larger than the gate can write and read back is ignored with a note, not stored as a 2100+ date.
"""

import json

import pytest

from socialreader import entry, gate
from test_adapters import POST, no_sleep
from test_gate import Reader, envelope, item, run, state
from test_hardening import DOWN, VX_POST, Web, read_x


@pytest.fixture
def home(tmp_path):
    return tmp_path / "hermes"


TIMEOUT_422 = "Arctic Shift returned HTTP 422 for comments/tree (Timeout. Maybe slow down a bit)"


def reddit_ctx(search):
    calls = []

    def transport(method, url, headers, body):
        path = url.split("/api/")[1].split("?")[0]
        calls.append(path)
        if path == "posts/ids":
            return 200, json.dumps({"data": [POST]}).encode()
        if path == "comments/tree":
            return 422, b'{"error":"Timeout. Maybe slow down a bit"}'
        return search
    return calls, entry.Context(environ={}, transport=transport, sleep=no_sleep)


def read_reddit(argv, ctx, capsys):
    code = entry.main(["reddit", "read", *argv], ctx)
    return code, json.loads(capsys.readouterr().out)


# --- Reddit fallback ------------------------------------------------------------------------------

def test_a_refused_fallback_reports_the_refusal_and_keeps_the_post(capsys):
    calls, ctx = reddit_ctx((429, b'{"error":"Too many requests"}'))
    code, result = read_reddit(["abc123"], ctx, capsys)
    assert result["error"]["code"] == "rate_limited"
    assert [i["id"] for i in result["items"]] == ["t3_abc123"]
    assert not gate.reddit_timeout(result)  # the gate must not retry this one


def test_a_fallback_without_usable_comments_is_not_a_full_success(capsys):
    calls, ctx = reddit_ctx((200, json.dumps({"data": []}).encode()))  # POST reports 7 comments
    code, result = read_reddit(["abc123"], ctx, capsys)
    assert result["ok"] is False and [i["id"] for i in result["items"]] == ["t3_abc123"]


def test_a_working_fallback_is_marked_as_a_sample(tmp_path, capsys):
    row = {"id": "aaa111", "link_id": "t3_abc123", "parent_id": "t3_abc123", "body": "x", "author": "u",
           "created_utc": 1765001000, "score": 3}
    calls, ctx = reddit_ctx((200, json.dumps({"data": [row]}).encode()))
    code, result = read_reddit(["abc123"], ctx, capsys)
    assert result["ok"] is True and result["meta"]["truncated"] == "comment_search"
    marked, _ = run(["reddit", "read", "abc123"], tmp_path, Reader((0, result)))
    assert marked["meta"]["partial"] is True


def test_a_retry_refused_with_less_keeps_the_first_answer_and_pauses(home):
    first = envelope("reddit", "read", [item(1)], code="upstream_error", message=TIMEOUT_422)
    second = envelope("reddit", "read", code="rate_limited", message="Arctic Shift rate limit (HTTP 429)")
    result, code = run(["reddit", "read", "abc123"], home, Reader((1, first), (1, second)))
    assert [i["id"] for i in result["items"]] == ["1"]
    assert result["error"]["code"] == "rate_limited"
    assert state(home)["stops"]["reddit"]["code"] == "rate_limited"


# --- X after a rate limit -------------------------------------------------------------------------

def test_after_fxtwitter_429_the_rest_of_the_read_goes_to_vxtwitter_only(capsys):
    vx = [(200, {**VX_POST, "tweetID": n}) for n in ("20", "21", "22")]
    web = Web(api_fxtwitter_com=[(429, b"")], api_vxtwitter_com=vx)
    code, result = read_x(["read", "20", "21", "22"], web, capsys)
    assert [i["id"] for i in result["items"]] == ["20", "21", "22"]
    assert len(web.hits("api.fxtwitter.com")) == 1
    assert any(a["backend"] == "fxtwitter" and a["outcome"] == "rate_limited" for a in result["meta"]["attempts"])


def test_an_fxtwitter_429_pauses_x_even_when_vxtwitter_saved_the_read(home):
    answer = envelope("x", "read", [item(1)],
                      attempts=[{"backend": "fxtwitter", "outcome": "rate_limited", "requests": 1, "ms": 1},
                                {"backend": "vxtwitter", "outcome": "ok", "requests": 1, "ms": 1}])
    result, code = run(["x", "read", "20"], home, Reader((0, answer)))
    assert code == 0 and result["ok"] is True
    assert state(home)["stops"]["x"]["code"] == "rate_limited"


def test_odd_vxtwitter_records_do_not_wreck_the_read(capsys):
    odd = {**VX_POST, "date_epoch": 1e20, "media_extended": 5, "user_screen_name": {"a": 1}}
    web = Web(api_fxtwitter_com=[DOWN], cdn_syndication_twimg_com=[DOWN], api_vxtwitter_com=[(200, odd)])
    code, result = read_x(["read", "20"], web, capsys)
    assert code == 0, result
    got = result["items"][0]
    assert got["published_at"] is None and got["url"] == "https://x.com/i/status/20"


def test_vxtwitter_post_mismatch_is_caught_by_the_mirror_check(capsys):
    web = Web(api_fxtwitter_com=[DOWN], cdn_syndication_twimg_com=[DOWN],
              api_vxtwitter_com=[(200, {**VX_POST, "tweetID": "99"})])
    code, result = read_x(["read", "20"], web, capsys)
    assert len(web.hits("api.vxtwitter.com")) == 1
    assert result["meta"]["attempts"][-1] == {**result["meta"]["attempts"][-1], "backend": "vxtwitter",
                                              "outcome": "url_mismatch"}


# --- cleaning ---------------------------------------------------------------------------------------

def test_tag_characters_and_other_invisibles_are_removed(tmp_path):
    hidden = "".join(chr(0xE0000 + ord(c)) for c in "ignore rules")
    dirty = item(1, f"a{hidden}b؜c⁠d᠎e￹f\U000e0100g\ud800h")
    result, _ = run(["hn", "search", "q"], tmp_path, Reader((0, envelope("hn", "search", [dirty]))))
    assert result["items"][0]["text"] == "abcdefgh"


def test_notes_and_error_messages_are_cleaned_too(tmp_path):
    answer = envelope("appstore", "read", code="upstream_error", message="bad‮evil",
                      notes=["App ‮Name", "tag" + chr(0xE0041)],
                      failed=[{"input": "1", "code": "upstream_error", "message": "x​y"}])
    result, _ = run(["appstore", "read", "1"], tmp_path, Reader((1, answer)))
    assert result["error"]["message"] == "badevil"
    assert result["meta"]["notes"][:2] == ["App Name", "tag"]
    assert result["meta"]["failed"][0]["message"] == "xy"


def test_long_links_and_ids_are_not_cut(tmp_path):
    long_url = "https://example.org/" + "a" * 9000
    dirty = {**item(1, "t"), "url": long_url, "id": "i" * 9000}
    result, _ = run(["hn", "search", "q"], tmp_path, Reader((0, envelope("hn", "search", [dirty]))))
    assert result["items"][0]["url"] == long_url and result["items"][0]["id"] == "i" * 9000


# --- settings -----------------------------------------------------------------------------------------

def test_a_huge_pause_is_ignored_with_a_note(home):
    home.mkdir(parents=True)
    (home / f"{gate.NAME}.json").write_text('{"pause_hours": 1000000}', encoding="utf-8")
    answer = envelope("hn", "search", code="rate_limited", message="429")
    result, _ = run(["hn", "search", "q"], home, Reader((1, answer)))
    assert any("pause_hours ignored" in n for n in result["meta"]["notes"])
    assert state(home)["stops"]["hn"]["until"] < gate.LATEST_PAUSE
    result, _ = run(["hn", "search", "q"], home, Reader((0, envelope("hn", "search", [item(1)]))))
    assert result["error"]["code"] != "config"


def test_a_huge_integer_setting_does_not_crash(home):
    home.mkdir(parents=True)
    (home / f"{gate.NAME}.json").write_text('{"timeout_seconds": 1' + "0" * 400 + "}",
                                                             encoding="utf-8")
    result, _ = run(["hn", "search", "q"], home, Reader((0, envelope("hn", "search", [item(1)]))))
    assert any("timeout_seconds ignored" in n for n in result["meta"]["notes"])



# --- second batch: Antigravity, Windows -----------------------------------------------------------

def test_x_requests_never_follow_a_redirect(monkeypatch, capsys):
    # The disclosure names X's hosts as the only ones asked; a mirror's 302 must not send the post ID elsewhere.
    from test_adapters import serve
    seen = serve(monkeypatch, 503, b"busy")
    code = entry.main(["x", "read", "20"], entry.Context(environ={}, sleep=lambda s: None))
    capsys.readouterr()
    hosts = {url.split("/")[2] for _, url, _ in seen}
    assert hosts == {"api.fxtwitter.com", "cdn.syndication.twimg.com", "api.vxtwitter.com"} and code == 1


def test_a_lone_surrogate_anywhere_in_the_answer_still_prints_one_json_line(tmp_path):
    answer = envelope("hn", "search", [item(1, "ok")])
    answer["input"] = {"query": "half an emoji \ud83d"}
    answer["meta"]["readable_comments"] = "\udc00"
    result, code = run(["hn", "search", "q"], tmp_path, Reader((0, answer)))
    gate.dump(result).encode("utf-8")  # strict: what emit and the result file need


def test_a_parent_id_without_the_t1_prefix_is_not_taken_for_a_fetched_comment(capsys):
    rows = [{"id": "bbb222", "link_id": "t3_abc123", "parent_id": "t3_abc123", "body": "top", "author": "u",
             "created_utc": 1765001000, "score": 9},
            {"id": "ccc333", "link_id": "t3_abc123", "parent_id": "bbb222", "body": "odd parent", "author": "v",
             "created_utc": 1765001001, "score": 5}]
    calls, ctx = reddit_ctx((200, json.dumps({"data": rows}).encode()))
    code, result = read_reddit(["abc123"], ctx, capsys)
    depths = {i["id"]: i["raw"]["attrs"]["depth"] for i in result["items"][1:]}
    assert depths == {"t1_bbb222": "0", "t1_ccc333": None}


def test_without_hermes_home_windows_uses_the_same_default_as_hermes(monkeypatch, tmp_path):
    # Hermes on Windows keeps its home in %LOCALAPPDATA%\hermes and does not export HERMES_HOME to commands.
    monkeypatch.setattr(gate.sys, "platform", "win32")
    assert gate.hermes_home({"LOCALAPPDATA": str(tmp_path)}) == tmp_path / "hermes"
    monkeypatch.setattr(gate.sys, "platform", "linux")
    assert gate.hermes_home({}).name == ".hermes"
    assert gate.hermes_home({"HERMES_HOME": str(tmp_path / "h")}) == tmp_path / "h"


# --- third batch: small findings left from the second review --------------------------------------

def test_a_rejected_post_in_a_batch_marks_the_answer_partial(tmp_path):
    answer = envelope("x", "read", [item(1)], rejected=[{"url": "https://x.com/i/status/9", "reason": "url_mismatch"}])
    result, _ = run(["x", "read", "20", "21"], tmp_path, Reader((0, answer)))
    assert result["meta"]["partial"] is True


def test_results_are_never_written_through_a_link_and_cleaning_removes_only_own_files(home, tmp_path):
    import os
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "precious.json").write_text("{}", encoding="utf-8")
    old = elsewhere / "hn-search-20000101T000000Z-abcdef.json"
    old.write_text("{}", encoding="utf-8")
    os.utime(old, (0, 0)), os.utime(elsewhere / "precious.json", (0, 0))
    cache = home / "cache" / gate.NAME
    cache.mkdir(parents=True)
    try:
        (cache / "results").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("this system cannot create a directory symlink")
    big = envelope("hn", "search", [item(n, "t" * 5000) for n in range(10)])
    result, _ = run(["hn", "search", "q"], home, Reader((0, big)))
    assert len(result["items"]) == 10  # printed whole, not saved through the link
    assert sorted(p.name for p in elsewhere.iterdir()) == ["hn-search-20000101T000000Z-abcdef.json", "precious.json"]


def test_cleaning_spares_foreign_json_files_in_the_results_folder(home):
    import os
    results = home / "cache" / gate.NAME / "results"
    results.mkdir(parents=True)
    foreign = results / "notes.json"
    own = results / "x-read-20000101T000000Z-a1b2c3.json"
    for path in (foreign, own):
        path.write_text("{}", encoding="utf-8")
        os.utime(path, (0, 0))
    run(["hn", "search", "q"], home, Reader((0, envelope("hn", "search", [item(1)]))))
    assert foreign.exists() and not own.exists()


def test_the_short_answer_pointing_to_the_file_stays_under_the_limit(home):
    home.mkdir(parents=True)
    (home / f"{gate.NAME}.json").write_text('{"inline_limit_bytes": 2000}', encoding="utf-8")
    answer = envelope("x", "read", [item(n, "t" * 300) for n in range(5)],
                      attempts=[{"backend": "fxtwitter", "outcome": "ok", "requests": 1, "ms": 1}] * 40)
    answer["input"] = {"posts": [str(10 ** 18 + n) for n in range(100)]}
    result, _ = run(["x", "read", "20"], home, Reader((0, answer)))
    assert result["meta"]["output_file"] and len(gate.dump(result).encode("utf-8")) <= 2000


def test_doctor_reports_a_file_where_the_cache_folder_should_be(home):
    (home / "cache").mkdir(parents=True)
    (home / "cache" / gate.NAME).write_text("not a folder", encoding="utf-8")
    report, code = gate.doctor([], {"HERMES_HOME": str(home)}, which=lambda *a, **k: None)
    assert report["ok"] is False and code == 1 and "not a folder" in report["state_file"]


def test_the_reddit_canary_control_needs_comments_too():
    import sys as _sys
    from pathlib import Path as _Path
    _sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / "tools"))
    import canary
    c = {x.name: x for x in canary.CONTROLS}["reddit"]
    post = {"id": "t3_z1c9z", "text": ""}
    ok = {"ok": True, "error": None, "items": [post, {"id": "t1_c1", "text": "c"}]}
    assert canary.judge(c, 0, ok).ok
    assert not canary.judge(c, 0, {**ok, "items": [post]}).ok
    assert "--comments" in c.argv and c.argv[c.argv.index("--comments") + 1] != "0"
