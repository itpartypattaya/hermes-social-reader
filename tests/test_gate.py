"""The gate (read.py), against a stand-in reader.

What the gate must do, in the user's terms:
- The agent can run only the actions in the table, with only their flags. Anything else is refused with a
  usage envelope (exit 2) and no reader is started: nothing reaches a source.
- A search word that starts with "-" stays a search word; it can never turn into a flag of the reader.
- `--fields` always includes `url` (the agent may cite only returned URLs); `--brief` and `--fields` exclude
  each other.
- The reader never sees proxy variables, tokens or keys from the agent's environment.
- When a source refuses (rate limit, block, LinkedIn's login wall), the gate stops asking it for a while,
  and only it: a rate limit on FxTwitter pauses every X action; one blocked X post pauses nothing; a network
  error pauses nothing. A partial X read that ends in a rate limit still returns its posts, and pauses X.
- An Arctic Shift "Timeout" (HTTP 422) is retried exactly once.
- A pause ends by itself after the set time. If the pause file is unreadable, every source counts as paused
  (fail closed) and the answer says how to clear it.
- A large answer goes to a file; stdout stays one valid envelope that points to it; the file holds exactly
  the original envelope; old files are deleted.
- The reader's exit code passes through (66 = nothing found).
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from socialreader import gate

NOW = 1_800_000_000.0


def envelope(channel, action, items=(), code=None, message="x", **meta):
    return {"ok": code is None, "channel": channel, "action": action, "input": {}, "backend": "b",
            "items": list(items), "meta": {"attempts": [], "sources": {}, "rejected": [], "failed": [],
                                           "truncated": None, "notes": [], **meta},
            "error": {"code": code, "message": message} if code else None}


def item(n, text="t"):
    return {"id": str(n), "url": f"https://example.org/{n}", "title": None, "author": "a", "published_at": None,
            "text": text, "source": "s", "engagement": None, "raw": None}


class Reader:
    """Stand-in for the reader process: answers with the given (exit code, envelope) pairs in turn."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, argv, env, timeout):
        self.calls.append({"argv": argv, "env": env, "timeout": timeout})
        code, result = self.answers.pop(0)
        return code, (json.dumps(result) + "\n").encode()


@pytest.fixture
def home(tmp_path):
    return tmp_path / "hermes"


def run(argv, home, reader, *, clock=lambda: NOW, environ=None, sleep=None):
    environ = {"HERMES_HOME": str(home), **(environ or {})}
    slept = []
    result, code = gate.run_action(argv, environ, reader=reader, clock=clock,
                                   sleep=sleep or slept.append)
    json.dumps(result)  # always serialisable
    return result, code


def state(home):
    return json.loads((home / "cache" / gate.NAME / "state.json").read_text(encoding="utf-8"))


# --- the table of actions --------------------------------------------------------------------------

@pytest.mark.parametrize("argv", [
    ["x", "search", "hermes"],                       # not an action of this plugin
    ["x", "timeline", "jack"],
    ["reddit", "search", "python"],
    ["youtube", "read", "dQw4w9WgXcQ"],
    ["linkedin", "profile", "https://www.linkedin.com/in/someone"],
    ["instagram", "read", "https://www.instagram.com/p/x/"],
    ["check", "hn"],
    ["x", "read", "20", "--backend", "x-graphql"],   # upstream flags that select a logged-in backend
    ["x", "read", "20", "--cdp", "http://127.0.0.1:9222"],
    ["reddit", "read", "abc123", "--backend", "ego" + "-browser"],
    ["hn", "search", "q", "--brief", "--fields", "url"],
    ["hn", "search", "q", "--lim", "5"],             # no abbreviations
    [],
])
def test_anything_outside_the_table_is_usage_and_starts_no_reader(argv, home):
    reader = Reader()
    result, code = run(argv, home, reader)
    assert code == 2 and result["error"]["code"] == "usage"
    assert reader.calls == []


def test_a_value_starting_with_a_dash_is_passed_after_the_separator(home):
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    run(["hn", "search", "--limit", "5", "--", "-rf"], home, reader)
    argv = reader.calls[0]["argv"]
    assert argv[:2] == ["hn", "search"]
    assert argv[argv.index("--") + 1:] == ["-rf"]
    assert "--limit" in argv[:argv.index("--")]


def test_every_positional_goes_after_the_separator(home):
    reader = Reader((0, envelope("x", "read", [item(1)])))
    run(["x", "read", "20", "21"], home, reader)
    assert reader.calls[0]["argv"] == ["x", "read", "--", "20", "21"]


def test_fields_without_url_get_url(home):
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    run(["hn", "search", "q", "--fields", "id,title"], home, reader)
    argv = reader.calls[0]["argv"]
    assert argv[argv.index("--fields") + 1] == "id,title,url"


def test_fields_with_url_are_kept_as_given(home):
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    run(["hn", "search", "q", "--fields", "url,text"], home, reader)
    argv = reader.calls[0]["argv"]
    assert argv[argv.index("--fields") + 1] == "url,text"


def test_unknown_field_is_usage(home):
    reader = Reader()
    result, code = run(["hn", "search", "q", "--fields", "id,cookies"], home, reader)
    assert code == 2 and reader.calls == []


# --- environment -----------------------------------------------------------------------------

def test_only_listed_variables_reach_the_reader(home):
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    environ = {"PATH": "/bin", "HOME": "/home/u", "LANG": "C.UTF-8", "HTTPS_PROXY": "http://proxy:3128",
               "https_proxy": "http://proxy:3128", "ALL_PROXY": "socks5://p:1", "AUTH" + "_TOKEN": "secret",
               "CT" + "0": "secret", "OPENAI_API_KEY": "sk-secret", "PYTHONPATH": "/evil"}
    run(["hn", "search", "q"], home, reader, environ=environ)
    assert reader.calls[0]["env"] == {"PATH": "/bin", "HOME": "/home/u", "LANG": "C.UTF-8"}


def test_the_real_reader_is_started_isolated_without_stdin(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"{}", stderr=b"")

    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    gate.run_reader(["hn", "search", "--", "q"], {"PATH": "/bin"}, 30)
    cmd = seen["cmd"]
    assert cmd[0] == sys.executable and "-I" in cmd[1:cmd.index(str(gate.ENTRY))]
    assert cmd[cmd.index(str(gate.ENTRY)) + 1:] == ["hn", "search", "--", "q"]
    assert seen["stdin"] is subprocess.DEVNULL
    assert seen["env"] == {"PATH": "/bin"} and seen["timeout"] == 30


# --- pauses ----------------------------------------------------------------------------------

def test_rate_limit_on_fxtwitter_pauses_every_x_action(home):
    reader = Reader((1, envelope("x", "replies", code="rate_limited")))
    run(["x", "replies", "20"], home, reader)
    for argv in (["x", "read", "20"], ["x", "thread", "20"], ["x", "replies", "20"]):
        result, code = run(argv, home, Reader())
        assert code == 1 and result["error"]["code"] == "rate_limited"
        assert "paused until" in result["error"]["message"]


def test_a_pause_on_one_source_leaves_the_others(home):
    run(["x", "replies", "20"], home, Reader((1, envelope("x", "replies", code="rate_limited"))))
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    result, code = run(["hn", "search", "q"], home, reader)
    assert code == 0 and len(reader.calls) == 1


def test_a_blocked_single_x_post_pauses_nothing(home):
    run(["x", "read", "20"], home, Reader((1, envelope("x", "read", code="blocked"))))
    reader = Reader((0, envelope("x", "read", [item(1)])))
    result, code = run(["x", "read", "21"], home, reader)
    assert code == 0 and len(reader.calls) == 1


def test_a_blocked_thread_pauses_x(home):
    run(["x", "thread", "20"], home, Reader((1, envelope("x", "thread", code="blocked"))))
    result, code = run(["x", "read", "21"], home, Reader())
    assert result["error"]["code"] == "blocked"


def test_linkedin_login_wall_pauses_linkedin(home):
    url = "https://www.linkedin.com/posts/a_b-activity-7000000000000000000-x"
    run(["linkedin", "read", url], home, Reader((1, envelope("linkedin", "read", code="auth_failed"))))
    result, code = run(["linkedin", "read", url], home, Reader())
    assert code == 1 and result["error"]["code"] == "auth_failed"


def test_auth_failed_elsewhere_pauses_nothing(home):
    run(["appstore", "read", "1"], home, Reader((1, envelope("appstore", "read", code="auth_failed"))))
    reader = Reader((0, envelope("appstore", "read", [item(1)])))
    run(["appstore", "read", "1"], home, reader)
    assert len(reader.calls) == 1


@pytest.mark.parametrize("code_", ["network_error", "timeout", "upstream_error", "not_found"])
def test_failures_that_are_not_refusals_pause_nothing(home, code_):
    run(["hn", "search", "q"], home, Reader((1, envelope("hn", "search", code=code_))))
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    run(["hn", "search", "q"], home, reader)
    assert len(reader.calls) == 1


def test_partial_x_read_with_rate_limit_returns_its_posts_and_pauses_x(home):
    partial = envelope("x", "read", [item(1), item(2)], code="rate_limited")
    result, code = run(["x", "read", "1", "2", "3"], home, Reader((1, partial)))
    assert code == 1 and [i["id"] for i in result["items"]] == ["1", "2"]
    assert result["error"]["code"] == "rate_limited"
    assert "x" in state(home)["stops"]
    _, code = run(["x", "read", "4"], home, Reader())
    assert code == 1


def test_a_pause_ends_after_the_set_time(home):
    run(["hn", "search", "q"], home, Reader((1, envelope("hn", "search", code="rate_limited"))))
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    result, code = run(["hn", "search", "q"], home, reader, clock=lambda: NOW + 6 * 3600 + 1)
    assert code == 0 and len(reader.calls) == 1
    assert "hn" not in state(home)["stops"]


def test_a_pause_is_still_on_just_before_the_set_time(home):
    run(["hn", "search", "q"], home, Reader((1, envelope("hn", "search", code="rate_limited"))))
    reader = Reader()
    _, code = run(["hn", "search", "q"], home, reader, clock=lambda: NOW + 6 * 3600 - 1)
    assert code == 1 and reader.calls == []


def test_pause_length_comes_from_settings(home):
    home.mkdir(parents=True)
    (home / f"{gate.NAME}.json").write_text(json.dumps({"pause_hours": 1}), encoding="utf-8")
    run(["hn", "search", "q"], home, Reader((1, envelope("hn", "search", code="rate_limited"))))
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    _, code = run(["hn", "search", "q"], home, reader, clock=lambda: NOW + 3601)
    assert code == 0


@pytest.mark.parametrize("content", ["", "{", '{"stops": []}', '{"stops": {"x": {"until": "soon"}}}', "[]"])
def test_unreadable_pause_file_keeps_every_source_paused_until_reset(home, content):
    folder = home / "cache" / gate.NAME
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(content, encoding="utf-8")
    reader = Reader()
    result, code = run(["hn", "search", "q"], home, reader)
    assert reader.calls == [] and code == 2
    assert any("doctor --reset" in note for note in result["meta"]["notes"])
    report, code = gate.doctor(["--reset"], {"HERMES_HOME": str(home)}, clock=lambda: NOW)
    assert report["state_file"] == "ok"
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    _, code = run(["hn", "search", "q"], home, reader)
    assert code == 0 and len(reader.calls) == 1


def test_doctor_reset_lifts_a_pause(home):
    run(["hn", "search", "q"], home, Reader((1, envelope("hn", "search", code="rate_limited"))))
    report, _ = gate.doctor([], {"HERMES_HOME": str(home)}, clock=lambda: NOW)
    assert "hn" in report["paused"]
    gate.doctor(["--reset"], {"HERMES_HOME": str(home)}, clock=lambda: NOW)
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    _, code = run(["hn", "search", "q"], home, reader)
    assert code == 0


def test_state_is_written_whole_without_leftover_temp_files(home):
    run(["hn", "search", "q"], home, Reader((1, envelope("hn", "search", code="rate_limited"))))
    folder = home / "cache" / gate.NAME
    assert sorted(p.name for p in folder.iterdir()) == ["state.json"]


# --- Reddit retry ----------------------------------------------------------------------------

TIMEOUT_422 = "Arctic Shift returned HTTP 422 for comments/tree (Timeout. Maybe slow down a bit)"


def test_arctic_shift_timeout_is_retried_exactly_once(home):
    reader = Reader((1, envelope("reddit", "read", code="upstream_error", message=TIMEOUT_422)),
                    (1, envelope("reddit", "read", code="upstream_error", message=TIMEOUT_422)))
    slept = []
    result, code = run(["reddit", "read", "abc123"], home, reader, sleep=slept.append)
    assert len(reader.calls) == 2 and slept == [gate.REDDIT_RETRY_SECONDS]
    assert code == 1


def test_arctic_shift_retry_returns_the_second_answer(home):
    reader = Reader((1, envelope("reddit", "read", code="upstream_error", message=TIMEOUT_422)),
                    (0, envelope("reddit", "read", [item(1)])))
    result, code = run(["reddit", "read", "abc123"], home, reader)
    assert code == 0 and result["ok"] and len(reader.calls) == 2


def test_a_failed_retry_keeps_the_first_answer_that_already_had_the_post(home):
    # Requirement: when the archive times out twice, the user still gets the post the first try read,
    # not the emptier second answer. Both tries' attempts stay in meta.
    first = envelope("reddit", "read", [item(1)], code="upstream_error", message=TIMEOUT_422,
                     attempts=[{"backend": "arctic-shift", "outcome": "upstream_error", "requests": 2, "ms": 1}])
    second = envelope("reddit", "read", code="upstream_error", message=TIMEOUT_422,
                      attempts=[{"backend": "arctic-shift", "outcome": "upstream_error", "requests": 1, "ms": 2}])
    reader = Reader((1, first), (1, second))
    result, code = run(["reddit", "read", "abc123"], home, reader)
    assert code == 1 and len(reader.calls) == 2
    assert [i["id"] for i in result["items"]] == ["1"]
    assert [a["ms"] for a in result["meta"]["attempts"]] == [1, 2]
    assert any("first answer" in note for note in result["meta"]["notes"])


def test_other_reddit_errors_are_not_retried(home):
    reader = Reader((1, envelope("reddit", "read", code="upstream_error", message="HTTP 500")))
    run(["reddit", "read", "abc123"], home, reader)
    assert len(reader.calls) == 1


# --- large answers ---------------------------------------------------------------------------

def test_large_answer_goes_to_a_file_that_holds_the_original_envelope(home):
    original = envelope("hn", "read", [item(n, "x" * 500) for n in range(100)], code="rate_limited",
                        failed=[{"input": "9", "code": "not_found", "message": "gone"}], truncated="request_cap")
    result, code = run(["hn", "read", "1"], home, Reader((1, original)))
    stdout = json.loads(json.dumps(result))
    assert len(json.dumps(stdout)) < 20000
    assert stdout["items"] == [] and stdout["meta"]["items_in_file"] == 100
    assert stdout["error"] == original["error"] and stdout["meta"]["truncated"] == "request_cap"
    assert stdout["meta"]["failed"] == original["meta"]["failed"]
    saved = json.loads(Path(stdout["meta"]["output_file"]).read_text(encoding="utf-8"))
    assert saved["items"] == original["items"]
    assert saved["error"] == original["error"] and saved["meta"]["failed"] == original["meta"]["failed"]
    assert code == 1


def test_large_answer_with_items_keeps_exit_code_zero(home):
    original = envelope("hn", "read", [item(n, "x" * 500) for n in range(100)])
    result, code = run(["hn", "read", "1"], home, Reader((0, original)))
    assert code == 0 and result["ok"]


@pytest.mark.skipif(os.name == "nt", reason="file modes are POSIX")
def test_saved_answer_is_readable_by_the_owner_only(home):
    original = envelope("hn", "read", [item(n, "x" * 500) for n in range(100)])
    result, _ = run(["hn", "read", "1"], home, Reader((0, original)))
    assert Path(result["meta"]["output_file"]).stat().st_mode & 0o777 == 0o600


def test_saved_answers_older_than_the_set_days_are_deleted(home):
    results = home / "cache" / gate.NAME / "results"
    results.mkdir(parents=True)
    old = results / "hn-read-20270101T000000Z-a1b2c3.json"  # names as save_result writes them
    fresh = results / "hn-read-20270110T000000Z-d4e5f6.json"
    old.write_text("{}", encoding="utf-8")
    fresh.write_text("{}", encoding="utf-8")
    os.utime(old, (NOW - 8 * 86400, NOW - 8 * 86400))
    os.utime(fresh, (NOW - 6 * 86400, NOW - 6 * 86400))
    run(["hn", "search", "q"], home, Reader((0, envelope("hn", "search", [item(1)]))))
    assert not old.exists() and fresh.exists()


def test_small_answer_is_printed_whole(home):
    original = envelope("hn", "search", [item(1)])
    result, _ = run(["hn", "search", "q"], home, Reader((0, original)))
    assert result["items"] == original["items"] and "output_file" not in result["meta"]


# --- exit codes and odd readers --------------------------------------------------------------

def test_nothing_found_passes_through_as_66(home):
    result, code = run(["hn", "search", "q"], home, Reader((66, envelope("hn", "search"))))
    assert code == 66 and result["ok"]


def test_a_reader_that_runs_out_of_time_is_a_timeout(home):
    def slow(argv, env, timeout):
        return None, b""
    result, code = run(["hn", "search", "q"], home, slow)
    assert code == 1 and result["error"]["code"] == "timeout"


def test_a_reader_without_an_envelope_is_an_upstream_error(home):
    def broken(argv, env, timeout):
        return 1, b"Traceback (most recent call last):\n"
    result, code = run(["hn", "search", "q"], home, broken)
    assert code == 1 and result["error"]["code"] == "upstream_error"


def test_hints_name_this_script_and_drop_actions_it_does_not_have(home):
    reader = Reader((0, envelope("youtube", "search", [item(1)],
                                 help=["rsrc youtube read -- <id>", "rsrc hn read <id> --comments 50",
                                       "Omit --brief for uncut item text."])))
    result, _ = run(["youtube", "search", "q"], home, reader)
    assert result["meta"]["help"] == ["read.py hn read <id> --comments 50", "Omit --brief for uncut item text."]


# --- settings --------------------------------------------------------------------------------

def test_a_channel_turned_off_in_settings_is_refused_without_a_reader(home):
    home.mkdir(parents=True)
    (home / f"{gate.NAME}.json").write_text(json.dumps({"channels_off": ["linkedin"]}), encoding="utf-8")
    reader = Reader()
    result, code = run(["linkedin", "read", "https://www.linkedin.com/posts/x"], home, reader)
    assert code == 2 and result["error"]["code"] == "config" and reader.calls == []


@pytest.mark.parametrize("content", ["{", "[]", '{"pause_hours": "six", "timeout_seconds": -1, "channels_off": "x"}'])
def test_broken_settings_fall_back_to_defaults_with_a_note(home, content):
    home.mkdir(parents=True)
    (home / f"{gate.NAME}.json").write_text(content, encoding="utf-8")
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    result, code = run(["hn", "search", "q"], home, reader)
    assert code == 0 and reader.calls[0]["timeout"] == gate.DEFAULTS["timeout_seconds"]
    assert any("settings" in note for note in result["meta"]["notes"])


# --- the real script, end to end (no network: refusals happen before any request) ------------

def run_script(*argv, home):
    script = Path(gate.SCRIPTS) / "read.py"
    env = {k: v for k, v in os.environ.items() if k in gate.PASSED_ENV}
    env["HERMES_HOME"] = str(home)
    done = subprocess.run([sys.executable, str(script), *argv], capture_output=True, env=env,
                          stdin=subprocess.DEVNULL, timeout=60, check=False)
    lines = done.stdout.decode("utf-8").splitlines()
    assert len(lines) == 1, done.stdout + done.stderr
    return done.returncode, json.loads(lines[0])


def test_end_to_end_reddit_share_link_is_refused_by_the_reader_without_a_request(home):
    code, result = run_script("reddit", "read", "https://www.reddit.com/r/Python/s/AbCd1234", home=home)
    assert code == 2 and result["error"]["code"] == "usage"
    assert "permanent link" in result["error"]["message"] and result["meta"]["attempts"] == []


def test_end_to_end_unknown_action_is_refused_by_the_gate(home):
    code, result = run_script("x", "timeline", "jack", home=home)
    assert code == 2 and "this plugin's actions" in result["error"]["message"]


def test_end_to_end_doctor_finds_the_vendor_tree_intact(home):
    code, report = run_script("doctor", home=home)
    assert code == 0 and report["vendor"] == "ok" and report["state_file"] == "ok"
