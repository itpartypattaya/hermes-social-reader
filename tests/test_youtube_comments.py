"""`youtube comments`, end to end in the reader process and through the gate, with only yt-dlp replaced.

Requirements, in the user's terms:
- `youtube comments <video link or ID> [--limit N] [--replies N] [--sort top|new]` reads one video's open comments
  with the user's own yt-dlp: no key, no cookies, no account. Links of every kind (watch, youtu.be, Shorts, live,
  embed, m.youtube.com) and a bare ID work; a playlist, a channel, another site or garbage is a usage error, and
  so are `--limit` outside 1-50 and `--replies` outside 0-5. Nothing runs then.
- One yt-dlp run per call, with the vendored fixed flags, `--skip-download --write-comments --no-js-runtimes
  --no-playlist --no-cache-dir --ignore-no-formats-error`, and ONE `--extractor-args youtube:` value holding the
  comment caps, the sort and `skip=hls,dash` (a second value would replace the first, caps included, and yt-dlp
  would read every comment). At most 100 comments: `limit` roots, `replies` replies each. 90 s, 32 MiB of output,
  a cleaned environment (no secrets of the caller's).
- `--ignore-no-formats-error` keeps comments readable where YouTube refuses only the player (servers, upcoming
  live events, age-restricted videos); the same flag turns a missing video into a placeholder, which is `not_found`,
  never "no comments".
- The answer: the video first (title, channel, day, views, the description's first 500 characters), then the
  comments in YouTube's order, each root followed by its replies (`raw.parent_id`, `raw.depth`). The reader cuts
  to the asked numbers itself. A comment carries the author's display name only (no ID, page or picture), the day
  it was posted (YouTube only says "N years ago": the notes say dates are approximate) and its likes.
- Comments turned off, none yet, and comments missing from the answer are three different notes; the last one
  marks the answer partial. So does a warning about the comments themselves; other warnings do not.
- YouTube asking this address to sign in is `blocked`, with no hint about cookies; it pauses `youtube comments`
  only, `youtube search` still runs. A rate limit (429) pauses YouTube. Age check, missing video, an old yt-dlp
  (before 2025.11.12), no yt-dlp, a timeout, too much output: each its own error, with no address from stderr.
- Through the gate: comments are cut at the comment length; an `ok` answer without the video is an error.
"""

import contextlib
import io
import json
import re
from pathlib import Path

import pytest

from rsrc import proc
from rsrc.channels import youtube
from socialreader import entry, gate

FIXTURES = Path(__file__).parent / "fixtures" / "youtube_comments"
RICK = "dQw4w9WgXcQ"
WATCH = "https://www.youtube.com/watch?v="


def fixture(name, **changes):
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    data.update(changes)
    return data


def stderr(name):
    return (FIXTURES / f"{name}.stderr.txt").read_text(encoding="utf-8")


def answer(name="normal", err=None, code=0, **changes):
    return code, json.dumps(fixture(name, **changes)), stderr(err or name)


def no_sleep(seconds):
    pytest.fail(f"the read slept {seconds} s")


def refuse_network(*args, **kwargs):
    pytest.fail("an HTTP request was made")


class Runner:
    """A fake `ctx.runner` for yt-dlp: answers (code, stdout, stderr) or raises an exception, and records calls."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, argv, timeout, *, env=None, **limits):
        self.calls.append({"argv": argv, "timeout": timeout, "env": env, "limits": limits})
        reply = self.answers.pop(0)
        if isinstance(reply, Exception):
            raise reply
        code, out, err = reply
        return proc.Result(code, out, err)

    def extractor_args(self, n=0):
        argv = self.calls[n]["argv"]
        return [argv[i + 1] for i, word in enumerate(argv) if word == "--extractor-args"]


ENVIRON = {"PATH": "/usr/bin", "HOME": "/home/u", "OPENAI_API_KEY": "secret", "LANG": "C.UTF-8"}


def run(argv, capsys, runner):
    code = entry.main(argv, entry.Context(environ=ENVIRON, transport=refuse_network, runner=runner, sleep=no_sleep))
    return code, json.loads(capsys.readouterr().out)


def comments(capsys, *extra, video=RICK, runner=None, reply=None):
    runner = runner or Runner(reply or answer())
    code, result = run(["youtube", "comments", *extra, "--", video], capsys, runner)
    result["_runner"] = runner
    return code, result


def dumped(result):
    return json.dumps({k: v for k, v in result.items() if k != "_runner"})


def kinds(result):
    return [i["raw"]["kind"] for i in result["items"]]


# --- input ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value", [
    RICK, f"https://www.youtube.com/watch?v={RICK}", f"https://youtu.be/{RICK}", f"https://m.youtube.com/watch?v={RICK}",
    f"https://www.youtube.com/shorts/{RICK}", f"https://www.youtube.com/live/{RICK}",
    f"https://www.youtube.com/embed/{RICK}", f"  https://www.youtube.com/watch?v={RICK}&t=42s "])
def test_every_kind_of_video_link_runs_once_on_the_watch_address(value, capsys):
    code, result = comments(capsys, video=value)
    assert code == 0 and len(result["_runner"].calls) == 1
    assert result["_runner"].calls[0]["argv"][-2:] == ["--", WATCH + RICK]


@pytest.mark.parametrize("value", [
    "garbage", "https://www.youtube.com/playlist?list=PL0123456789", "https://www.youtube.com/@MrBeast",
    "https://www.youtube.com/channel/UC0000000000000000000000", f"http://www.youtube.com/watch?v={RICK}",
    f"https://vimeo.com/{RICK}", "https://www.youtube.com/embed/videoseries?list=PL1", ""])
def test_anything_but_one_video_is_a_usage_error_without_a_run(value, capsys):
    code, result = comments(capsys, video=value, runner=Runner())
    assert code == 2 and result["error"]["code"] == "usage" and result["_runner"].calls == []


@pytest.mark.parametrize("flags", [["--limit", "0"], ["--limit", "51"], ["--replies", "-1"], ["--replies", "6"]])
def test_numbers_outside_their_range_are_a_usage_error_without_a_run(flags, capsys):
    code, result = comments(capsys, *flags, runner=Runner())
    assert code == 2 and result["error"]["code"] == "usage" and result["_runner"].calls == []


# --- the yt-dlp run ---------------------------------------------------------------------------------------

def test_the_run_has_the_fixed_flags_one_extractor_value_the_caps_and_the_limits(capsys):
    _, result = comments(capsys)
    call = result["_runner"].calls[0]
    argv = call["argv"]
    assert argv[:1 + len(youtube.FIXED)] == ["yt-dlp", *youtube.FIXED]
    for flag in ("--skip-download", "--write-comments", "--no-js-runtimes", "--no-playlist", "--no-cache-dir",
                 "--ignore-no-formats-error", "-j"):
        assert flag in argv
    assert result["_runner"].extractor_args() == ["youtube:max_comments=80,20,60,3;comment_sort=top;skip=hls,dash"]
    assert argv[-2:] == ["--", WATCH + RICK]
    assert call["timeout"] == 90 and call["limits"] == {"stdout_limit": youtube.META_LIMIT}
    assert "OPENAI_API_KEY" not in call["env"] and call["env"]["PYTHONUTF8"] == "1"
    assert set(call["env"]) <= {*youtube.PASSED_ENV, "PYTHONUTF8"}


@pytest.mark.parametrize("flags, expected", [
    (["--limit", "50", "--replies", "5", "--sort", "new"], "max_comments=100,50,50,5;comment_sort=new"),
    (["--limit", "30", "--replies", "3"], "max_comments=100,30,70,3;comment_sort=top"),
    (["--limit", "1", "--replies", "0"], "max_comments=1,1,0,0;comment_sort=top"),
])
def test_the_caps_follow_the_flags_and_never_pass_one_hundred(flags, expected, capsys):
    _, result = comments(capsys, *flags)
    assert result["_runner"].extractor_args() == [f"youtube:{expected};skip=hls,dash"]


# --- the answer -------------------------------------------------------------------------------------------

def test_the_video_comes_first_with_its_details_and_a_short_description(capsys):
    code, result = comments(capsys)
    video = result["items"][0]
    info = fixture("normal")
    assert code == 0 and video["raw"] == {"kind": "video"}
    assert video["id"] == RICK and video["url"] == WATCH + RICK
    assert video["title"] == info["title"] and video["author"] == info["channel"]
    assert video["published_at"] == "2009-10-25" and video["engagement"] == {"views": info["view_count"]}
    assert len(info["description"]) > 500 and video["text"] == info["description"][:500]
    assert any("description" in n and "500" in n for n in result["meta"]["notes"])


def test_a_short_description_is_whole_and_an_empty_one_is_none(capsys):
    _, result = comments(capsys, reply=answer(description="Short."))
    assert result["items"][0]["text"] == "Short."
    assert not any("description" in n for n in result["meta"]["notes"])
    _, result = comments(capsys, reply=answer(description=""))
    assert result["items"][0]["text"] is None


def test_comments_follow_in_youtube_order_each_root_with_its_replies(capsys):
    # Real data (19.12.2026): YouTube threads replies, so a reply may answer a reply; it goes one level deeper.
    _, result = comments(capsys)
    raw = fixture("normal")["comments"]
    items = result["items"][1:]
    assert [i["id"] for i in items] == [c["id"] for c in raw]
    depth = {}
    for item, source in zip(items, raw):
        if source["parent"] == "root":
            assert item["raw"]["kind"] == "comment" and item["raw"]["depth"] == 1 and item["raw"]["parent_id"] is None
        else:
            assert source["parent"] in depth  # what it answers came before it
            assert item["raw"]["kind"] == "reply" and item["raw"]["parent_id"] == source["parent"]
            assert item["raw"]["depth"] == depth[source["parent"]] + 1
        depth[source["id"]] = item["raw"]["depth"]
    assert max(depth.values()) >= 3  # the fixture has replies to replies


def test_a_reply_to_a_reply_counts_against_its_comments_share(capsys):
    data = fixture("normal")
    root = {**data["comments"][0], "id": "r1", "parent": "root"}
    chain = [root] + [{**root, "id": f"r1.{k}", "parent": "r1" if k == 0 else f"r1.{k - 1}"} for k in range(4)]
    _, result = comments(capsys, "--replies", "2", reply=(0, json.dumps({**data, "comments": chain}), stderr("normal")))
    assert [i["id"] for i in result["items"][1:]] == ["r1", "r1.0", "r1.1"]
    assert [i["raw"]["depth"] for i in result["items"][1:]] == [1, 2, 3]
    assert not any("Skipped" in n for n in result["meta"]["notes"])  # cut by the cap, not unreadable


def test_a_comment_carries_name_day_likes_and_a_link_but_nothing_else_about_its_author(capsys):
    _, result = comments(capsys)
    first = result["items"][1]
    source = fixture("normal")["comments"][0]
    assert first["author"] == source["author"] and first["text"] == source["text"]
    assert first["url"] == f"{WATCH}{RICK}&lc={source['id']}"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", first["published_at"])
    assert first["engagement"] == {"likes": source["like_count"]}
    assert set(first["raw"]) == {"kind", "parent_id", "depth", "time_text", "pinned", "by_uploader", "hearted",
                                 "edited"}
    whole = dumped(result)
    for leak in ("author_id", "author_url", "author_thumbnail", "yt3.ggpht", "UC000000000000000000000"):
        assert leak not in whole
    assert any("approximate" in n for n in result["meta"]["notes"])


def test_pinned_uploader_and_edited_comments_are_marked(capsys):
    _, result = comments(capsys, reply=answer("pinned"), video="6C-xmYnZ_Rc")
    pinned = [i for i in result["items"][1:] if i["raw"]["pinned"]]
    assert len(pinned) == 1 and pinned[0]["raw"]["by_uploader"] is True
    _, result = comments(capsys)
    edited = [i for i in result["items"][1:] if i["raw"]["edited"]]
    assert edited and all("(edited)" in i["raw"]["time_text"] for i in edited)


def test_a_comment_id_with_odd_characters_gets_no_link(capsys):
    data = fixture("normal")
    data["comments"][0]["id"] = "Ugw/../x?y"
    _, result = comments(capsys, reply=(0, json.dumps(data), stderr("normal")))
    assert result["items"][1]["url"] is None


def test_the_reader_cuts_to_the_asked_numbers_whatever_yt_dlp_returns(capsys):
    data = fixture("normal")
    roots = [{**c, "id": f"r{n}"} for n, c in enumerate(data["comments"][:1] * 60)]
    flood = []
    for root in roots:
        flood.append(root)
        flood += [{**root, "id": f"{root['id']}.{k}", "parent": root["id"]} for k in range(4)]
    _, result = comments(capsys, "--limit", "5", "--replies", "1", reply=(0, json.dumps({**data, "comments": flood}),
                                                                          stderr("normal")))
    assert kinds(result).count("comment") == 5 and kinds(result).count("reply") == 5
    _, result = comments(capsys, "--limit", "50", "--replies", "5", reply=(0, json.dumps({**data, "comments": flood}),
                                                                            stderr("normal")))
    assert len(result["items"]) - 1 == 100


def test_orphans_duplicates_and_empty_comments_are_skipped_and_counted(capsys):
    data = fixture("normal")
    good = data["comments"][:3]
    bad = [{**good[0]},  # the same ID again
           {**good[1], "id": "orphan.x", "parent": "nowhere"},
           {**good[2], "id": "noText", "text": ""},
           {**good[2], "id": None}]
    _, result = comments(capsys, reply=(0, json.dumps({**data, "comments": good + bad}), stderr("normal")))
    assert [i["id"] for i in result["items"][1:]] == [c["id"] for c in good]
    assert any("4" in n and "skipped" in n.lower() for n in result["meta"]["notes"])


# --- no comments, turned off, missing ---------------------------------------------------------------------

def test_a_video_without_comments_is_the_video_and_a_note(capsys):
    code, result = comments(capsys, reply=answer("empty"), video="W6E6vuBfdaw")
    assert code == 0 and kinds(result) == ["video"] and result["error"] is None
    assert any("no comments" in n for n in result["meta"]["notes"])


def test_turned_off_comments_say_so(capsys):
    code, result = comments(capsys, reply=answer("disabled"), video="XqZsoesa55w")
    assert code == 0 and kinds(result) == ["video"]
    assert any("turned off" in n for n in result["meta"]["notes"])


def test_an_upcoming_live_event_says_it_has_not_started(capsys):
    code, result = comments(capsys, reply=answer("upcoming"), video="CkgYbtpew7E")
    assert code == 0 and kinds(result) == ["video"]
    assert any("not started" in n for n in result["meta"]["notes"])


def test_comments_missing_from_the_answer_make_it_partial_not_empty(tmp_path):
    data = fixture("normal")
    del data["comments"]
    result, code = gate_run(["youtube", "comments", RICK], tmp_path, GateReader((0, json.dumps(data), stderr("normal"))))
    assert code == 0 and result["meta"]["partial"] is True
    assert any("did not return the comments" in n for n in result["meta"]["notes"])


def test_a_warning_about_the_comments_makes_the_answer_partial(tmp_path):
    err = stderr("normal") + "WARNING: [youtube] Detected YouTube comments looping. Stopping comment extraction " \
                             "as we probably cannot get any more.\n"
    result, _ = gate_run(["youtube", "comments", RICK], tmp_path, GateReader((0, json.dumps(fixture("normal")), err)))
    assert result["meta"]["partial"] is True and any("looping" in n for n in result["meta"]["notes"])


@pytest.mark.parametrize("name, video", [("normal", RICK), ("age", "HtVdAasjOgU"), ("disabled", "XqZsoesa55w")])
def test_warnings_about_formats_age_or_scripts_do_not_make_it_partial(name, video, tmp_path):
    result, code = gate_run(["youtube", "comments", video], tmp_path, GateReader(answer(name)))
    assert code == 0 and result["meta"]["partial"] is False


def test_a_server_refused_only_the_player_still_gets_the_comments(capsys):
    code, result = comments(capsys, reply=answer(err="server_botcheck"))
    assert code == 0 and result["error"] is None and len(result["items"]) == 1 + len(fixture("normal")["comments"])


# --- failures ---------------------------------------------------------------------------------------------

def test_a_missing_video_answered_with_a_placeholder_is_not_found(capsys):
    code, result = comments(capsys, reply=answer("gone"), video="aaaaaaaaaaa")
    assert code == 1 and result["error"]["code"] == "not_found" and not result["items"]


def test_a_placeholder_behind_a_bot_check_is_blocked_and_otherwise_an_upstream_error(capsys):
    placeholder = fixture("gone", id=RICK)
    err = stderr("server_botcheck")
    _, result = comments(capsys, reply=(0, json.dumps(placeholder), err))
    assert result["error"]["code"] == "blocked"
    _, result = comments(capsys, reply=(0, json.dumps(placeholder), stderr("normal")))
    assert result["error"]["code"] == "upstream_error" and not result["items"]


@pytest.mark.parametrize("body", ["{not json", "[1, 2]", json.dumps(fixture("normal")) + "\n" + json.dumps(fixture("normal")), ""],
                         ids=["not-json", "array", "two-objects", "nothing"])
def test_output_that_is_not_one_json_object_is_an_upstream_error(body, capsys):
    code, result = comments(capsys, reply=(0, body, stderr("normal")))
    assert code == 1 and result["error"]["code"] == "upstream_error"


@pytest.mark.parametrize("returned", ["jNQXAC9IVRw", None])
def test_another_or_no_video_id_in_the_answer_is_a_url_mismatch(returned, capsys):
    code, result = comments(capsys, reply=answer(id=returned))
    assert code == 1 and result["error"]["code"] == "url_mismatch"


def test_a_bot_check_is_blocked_without_a_word_about_cookies(capsys):
    code, result = comments(capsys, reply=answer(err="server_botcheck_error", code=1))
    assert code == 1 and result["error"]["code"] == "blocked"
    message = result["error"]["message"]
    assert "cookie" not in dumped(result).lower() and "http" not in message and "sign in" in message


@pytest.mark.parametrize("err, code, expected", [
    ("ERROR: [youtube] x: HTTP Error 429: Too Many Requests\n", 1, "rate_limited"),
    ("ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate for some users. Use "
     "--cookies-from-browser or --cookies for the authentication.\n", 1, "upstream_error"),
    ("ERROR: [youtube] aaaaaaaaaaa: This video is unavailable\n", 1, "not_found"),
    ("ERROR: [youtube] x: Private video. Sign in if you've been granted access to this video\n", 1, "not_found"),
])
def test_yt_dlp_errors_get_their_own_codes_and_plain_messages(err, code, expected, capsys):
    _, result = comments(capsys, reply=(code, "", err))
    assert result["error"]["code"] == expected
    message = result["error"]["message"]
    assert "rsrc" not in message and "cookie" not in message.lower()


def test_an_old_yt_dlp_is_a_config_error_naming_the_version_to_update_to(capsys):
    code, result = comments(capsys, reply=(2, "", stderr("old_ytdlp")))
    assert code == 2 and result["error"]["code"] == "config" and "2025.11.12" in result["error"]["message"]


@pytest.mark.parametrize("raised, expected", [(proc.Missing("yt-dlp"), "config"), (proc.Timeout(), "timeout"),
                                              (proc.Overflow(), "upstream_error")])
def test_no_yt_dlp_a_timeout_or_too_much_output_are_their_own_errors(raised, expected, capsys):
    _, result = comments(capsys, runner=Runner(raised))
    assert result["error"]["code"] == expected and not result["items"]


def test_no_address_from_stderr_reaches_the_answer(capsys):
    err = ("ERROR: unable to download https://rr3---sn-x.googlevideo.com/videoplayback?ip=203.0.113.9&id=1 "
           "rr3---sn-x.googlevideo.com/x ?ip=203.0.113.9\n")
    _, result = comments(capsys, reply=(1, "", err))
    whole = dumped(result)
    assert result["error"]["code"] == "upstream_error"
    for leak in ("googlevideo", "ip=", "203.0.113.9"):
        assert leak not in whole


def test_an_unknown_error_that_suggests_cookies_is_reported_without_that_advice(capsys):
    err = "ERROR: [youtube] x: Something new happened. Use --cookies-from-browser or --cookies to get past it\n"
    _, result = comments(capsys, reply=(1, "", err))
    assert result["error"]["code"] == "upstream_error" and "cookie" not in result["error"]["message"].lower()


# --- through the gate -------------------------------------------------------------------------------------

class GateReader:
    """The gate's reader, run in this process with a fake yt-dlp (the gate's own code runs unchanged)."""

    def __init__(self, *answers, environ=None):
        self.runner = Runner(*answers)
        self.calls = 0
        self.environ = environ or {}

    def __call__(self, argv, env, timeout):
        self.calls += 1
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = entry.main(argv, entry.Context(environ=self.environ, transport=refuse_network, runner=self.runner,
                                                  sleep=no_sleep))
        return code, out.getvalue().encode()


def gate_run(argv, home, reader, now=1_800_000_000.0):
    return gate.run_action(argv, {"HERMES_HOME": str(home)}, reader=reader, clock=lambda: now, sleep=no_sleep)


def state(home):
    return json.loads((home / "cache" / gate.NAME / "state.json").read_text(encoding="utf-8"))


def test_the_gate_passes_every_flag_to_the_reader(tmp_path):
    reader = GateReader(answer())
    result, code = gate_run(["youtube", "comments", "--limit", "5", "--replies", "0", "--sort", "new", RICK], tmp_path,
                            reader)
    assert code == 0 and reader.runner.extractor_args() == ["youtube:max_comments=5,5,0,0;comment_sort=new;skip=hls,dash"]


@pytest.mark.parametrize("flags", [["--limit", "many"], ["--replies", "x"], ["--sort", "old"]])
def test_the_gate_refuses_a_non_number_or_an_unknown_sort_without_running(flags, tmp_path):
    reader = GateReader()
    result, code = gate_run(["youtube", "comments", *flags, RICK], tmp_path, reader)
    assert code == 2 and result["error"]["code"] == "usage" and reader.calls == 0


def fake_yt_dlp(folder):
    """A PATH folder where `shutil.which("yt-dlp")` finds something (search checks before it runs)."""
    folder.mkdir()
    for name in ("yt-dlp", "yt-dlp.exe"):
        (folder / name).write_bytes(b"")
        (folder / name).chmod(0o755)
    return {"PATH": str(folder)}


def test_a_bot_check_pauses_comments_only_and_search_still_runs(tmp_path):
    reader = GateReader(answer(err="server_botcheck_error", code=1), (0, "", ""),
                        environ=fake_yt_dlp(tmp_path / "bin"))
    first, _ = gate_run(["youtube", "comments", RICK], tmp_path, reader)
    assert first["error"]["code"] == "blocked" and "cookie" not in json.dumps(first).lower()
    assert set(state(tmp_path)["stops"]) == {"youtube comments"}
    paused, code = gate_run(["youtube", "comments", RICK], tmp_path, reader)
    assert code == 1 and reader.calls == 1 and paused["error"]["code"] == "blocked"
    assert paused["meta"]["sources"] == {"yt-dlp": {"status": "skipped", "ms": None, "error_code": "blocked",
                                                    "tries": 0}}
    search, code = gate_run(["youtube", "search", "python"], tmp_path, reader)
    # I) the search reached yt-dlp and came back without an error (no results from the fake: exit 66)
    assert reader.calls == 2 and len(reader.runner.calls) == 2 and search["error"] is None and code == 66
    assert "ytsearch" in reader.runner.calls[1]["argv"][-1]


def test_a_rate_limit_on_comments_pauses_search_too(tmp_path):
    reader = GateReader((1, "", "ERROR: [youtube] x: HTTP Error 429: Too Many Requests\n"))
    first, _ = gate_run(["youtube", "comments", RICK], tmp_path, reader)
    assert first["error"]["code"] == "rate_limited" and set(state(tmp_path)["stops"]) == {"youtube"}
    for argv in (["youtube", "comments", RICK], ["youtube", "search", "python"]):
        paused, code = gate_run(argv, tmp_path, reader)
        assert code == 1 and paused["error"]["code"] == "rate_limited"
    assert reader.calls == 1


def test_a_finished_comments_pause_is_lifted_and_the_read_goes_out(tmp_path):
    reader = GateReader(answer(err="server_botcheck_error", code=1), answer())
    gate_run(["youtube", "comments", RICK], tmp_path, reader)
    later = 1_800_000_000.0 + 7 * 3600
    result, code = gate_run(["youtube", "comments", RICK], tmp_path, reader, now=later)
    assert code == 0 and reader.calls == 2 and state(tmp_path)["stops"] == {}


def test_an_ok_answer_without_the_video_is_an_error(tmp_path):
    def reader(argv, env, timeout):
        broken = {"ok": True, "channel": "youtube", "action": "comments", "input": {}, "backend": "yt-dlp",
                  "items": [], "meta": {"attempts": [], "notes": []}, "error": None}
        return 66, (json.dumps(broken) + "\n").encode()
    result, code = gate_run(["youtube", "comments", RICK], tmp_path, reader)
    assert code == 1 and result["error"]["code"] == "upstream_error"


def test_a_long_comment_is_cut_at_the_comment_length(tmp_path):
    data = fixture("normal", description="d" * 400)
    data["comments"] = [{**data["comments"][0], "text": "c" * 7000}]  # small enough to stay inline
    result, _ = gate_run(["youtube", "comments", RICK], tmp_path, GateReader((0, json.dumps(data), stderr("normal"))))
    assert result["items"][0]["text"] == "d" * 400
    text = result["items"][1]["text"]
    assert text.startswith("c" * gate.COMMENT_LIMIT) and "c" * (gate.COMMENT_LIMIT + 1) not in text


def test_doctor_shows_a_comments_pause_and_reset_lifts_it(tmp_path):
    now = 1_800_000_000.0
    gate_run(["youtube", "comments", RICK], tmp_path, GateReader(answer(err="server_botcheck_error", code=1)), now=now)
    report, _ = gate.doctor([], {"HERMES_HOME": str(tmp_path)}, clock=lambda: now)
    assert set(report["paused"]) == {"youtube comments"}
    gate.doctor(["--reset"], {"HERMES_HOME": str(tmp_path)}, clock=lambda: now)
    reader = GateReader(answer())
    result, code = gate_run(["youtube", "comments", RICK], tmp_path, reader, now=now)
    assert code == 0 and reader.calls == 1


# --- code review 19.12.2026 (Fable 5.2, Antigravity Neon) -------------------------------------------------

BOT_WARNINGS = stderr("server_botcheck")  # on a server every run carries the player's bot-check warning


@pytest.mark.parametrize("error, expected", [
    ("ERROR: [youtube] x: Unable to download API page: HTTP Error 500: Internal Server Error\n", "upstream_error"),
    ("ERROR: [youtube] x: Private video. Sign in if you've been granted access to this video\n", "not_found"),
    ("ERROR: [youtube] x: Unable to download webpage: <urlopen error [Errno 104] Connection reset by peer>\n",
     "upstream_error"),
])
def test_a_server_error_is_judged_by_its_error_line_not_by_the_players_warning(error, expected, capsys):
    # A) the warning says "not a bot" on every server run; only the ERROR line says what went wrong.
    _, result = comments(capsys, reply=(1, "", BOT_WARNINGS + error))
    assert result["error"]["code"] == expected


def test_the_message_tail_comes_from_the_last_error_line(capsys):
    err = "ERROR: [youtube] x: first problem\nWARNING: [youtube] something after it\n"
    _, result = comments(capsys, reply=(1, "", err))
    assert "first problem" in result["error"]["message"] and "something after" not in result["error"]["message"]


@pytest.mark.parametrize("warning, expected", [
    ("WARNING: [youtube] Sign in to confirm your age. This video may be inappropriate for some users.\n",
     "upstream_error"),
    ("WARNING: [youtube] HTTP Error 429: Too Many Requests\n", "rate_limited"),
    ("WARNING: [youtube] This video is unavailable\n", "not_found"),
    ("WARNING: [youtube] Sign in to confirm you’re not a bot.\n", "blocked"),
    ("", "upstream_error"),
])
def test_a_placeholder_is_judged_in_the_same_order_as_an_error(warning, expected, capsys):
    # B) an age-restricted placeholder is not a block: no pause for it.
    placeholder = fixture("gone", id=RICK)
    _, result = comments(capsys, reply=(0, json.dumps(placeholder), stderr("normal") + warning))
    assert result["error"]["code"] == expected


def test_an_unavailable_warning_does_not_throw_away_a_real_answer(capsys):
    # C) the channel and the comments came: the answer stands.
    err = stderr("normal") + "WARNING: [youtube] Video unavailable. This content is not available on this app\n"
    code, result = comments(capsys, reply=(0, json.dumps(fixture("normal")), err))
    assert code == 0 and result["error"] is None and len(result["items"]) > 1


def test_a_link_to_an_issue_comment_is_not_a_warning_about_comments(tmp_path):
    # D) "#issuecomment" in an address is not about the video's comments.
    err = stderr("normal") + "WARNING: [youtube] see https://github.com/yt-dlp/yt-dlp/issues/1#issuecomment-123\n"
    result, _ = gate_run(["youtube", "comments", RICK], tmp_path, GateReader((0, json.dumps(fixture("normal")), err)))
    assert result["meta"]["partial"] is False


def test_a_comment_warning_that_mentions_cookies_is_reported_without_its_text(tmp_path):
    err = stderr("normal") + "WARNING: [youtube] Comment pages need a login: use --cookies-from-browser\n"
    result, _ = gate_run(["youtube", "comments", RICK], tmp_path, GateReader((0, json.dumps(fixture("normal")), err)))
    assert result["meta"]["partial"] is True and "cookie" not in json.dumps(result).lower()


def test_cookie_advice_cut_in_the_middle_does_not_slip_into_the_message(capsys):
    line = "ERROR: [youtube] x: Use --cookies-from-browser " + "z" * 181 + "\n"  # the last 200 start at "okies"
    _, result = comments(capsys, reply=(1, "", line))
    assert "okies" not in result["error"]["message"] and "from-browser" not in result["error"]["message"]


@pytest.mark.parametrize("parent", [["root"], {"id": "x"}, 7, None])
def test_a_comment_with_an_odd_parent_is_skipped_not_the_whole_answer(parent, capsys):
    # E) an unhashable parent must not raise: the other comments stay.
    data = fixture("normal")
    data["comments"] = data["comments"][:2] + [{**data["comments"][2], "id": "odd", "parent": parent}]
    code, result = comments(capsys, reply=(0, json.dumps(data), stderr("normal")))
    assert code == 0 and [i["id"] for i in result["items"][1:]] == [c["id"] for c in data["comments"][:2]]


def test_asking_past_one_hundred_says_replies_stop_at_the_cap(capsys):
    # H) 50 comments x (1 + 5) asks for 300: YouTube's replies run out on the first comments.
    _, result = comments(capsys, "--limit", "50", "--replies", "5", reply=answer("big"))
    assert len(result["items"]) - 1 == 100
    assert any("100" in n and "replies" in n for n in result["meta"]["notes"])
    _, result = comments(capsys)
    assert not any("100-comment" in n for n in result["meta"]["notes"])


def test_a_hearted_comment_is_marked(capsys):
    data = fixture("normal")
    data["comments"][0]["is_favorited"] = True
    _, result = comments(capsys, reply=(0, json.dumps(data), stderr("normal")))
    assert result["items"][1]["raw"]["hearted"] is True and result["items"][2]["raw"]["hearted"] is False


def test_the_video_day_falls_back_to_the_timestamp_and_negative_counts_are_dropped(capsys):
    data = fixture("normal", upload_date=None, timestamp=1256428800, view_count=-5)  # 2009-10-25
    _, result = comments(capsys, reply=(0, json.dumps(data), stderr("normal")))
    assert result["items"][0]["published_at"] == "2009-10-25" and result["items"][0]["engagement"] is None
