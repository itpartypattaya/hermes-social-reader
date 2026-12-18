"""Fixes from the code review of 893339e (Codex, Antigravity, Fable).

Requirements:
- stdout is always one strict JSON line: a post with U+2028/U+2029/U+0085 or a NaN from a service does not split
  it or make it non-standard JSON.
- Two calls at once do not lose each other's pause, and a pause lifted by `doctor --reset` while a call runs does not
  come back. A pause that cannot be read as a sane time (NaN, infinite, absurd) counts as unreadable: fail closed,
  never a crash. Settings take finite positive numbers only; an unknown channel name in `channels_off` is reported.
- The pause file is owner-only on POSIX, like saved answers. A folder that cannot be written does not crash the
  call: the answer still comes back, with a note.
- The reader runs from the skill's own folder (a program planted in the agent's working folder is not run) and
  writes no bytecode.
- The pointer envelope of a large answer is small and says 0 items returned; hints and error texts name read.py.
- `doctor` notices any extra file in the vendor tree, not only Python files.
- An error while shaping the answer in the reader is an envelope, not a traceback.
"""

import io
import json
import os
import shutil
import sys

import pytest

from socialreader import entry, gate

from test_gate import NOW, Reader, envelope, item, run, state


# --- strict single-line stdout ---------------------------------------------------------------

def emitted(result, monkeypatch):
    buffer = io.BytesIO()
    fake = type("Out", (), {"buffer": buffer, "flush": lambda self: None})()
    monkeypatch.setattr(sys, "stdout", fake)
    gate.emit(result)
    return buffer.getvalue()


def strict(raw):
    def refuse(name):
        raise ValueError(f"non-standard JSON constant {name}")
    return json.loads(raw, parse_constant=refuse)


def test_line_separators_in_text_do_not_split_stdout(monkeypatch):
    out = emitted(envelope("x", "read", [item(1, "a b c\u0085d")]), monkeypatch)
    lines = out.decode("utf-8").splitlines()
    assert len(lines) == 1
    assert strict(lines[0])["items"][0]["text"] == "a b c\u0085d"


def test_nan_and_infinity_from_a_service_become_null(monkeypatch):
    answer = envelope("hn", "read", [item(1)])
    answer["items"][0]["raw"] = {"score": float("nan"), "big": float("inf"), "ok": 1.5}
    data = strict(emitted(answer, monkeypatch).decode("utf-8"))
    assert data["items"][0]["raw"] == {"score": None, "big": None, "ok": 1.5}


# --- pauses under concurrency and corruption -------------------------------------------------

class Nested(Reader):
    """A reader that lets something else happen while it "runs"."""

    def __init__(self, during, *answers):
        super().__init__(*answers)
        self.during = during

    def __call__(self, argv, env, timeout):
        self.during()
        return super().__call__(argv, env, timeout)


def test_a_parallel_call_does_not_erase_another_sources_pause(tmp_path):
    def x_gets_paused_meanwhile():
        run(["x", "read", "1"], tmp_path, Reader((1, envelope("x", "read", code="rate_limited"))))
    run(["reddit", "read", "abc123"], tmp_path,
        Nested(x_gets_paused_meanwhile, (1, envelope("reddit", "read", code="rate_limited"))))
    assert set(state(tmp_path)["stops"]) == {"x", "reddit"}


def test_a_reset_during_a_call_is_not_undone_by_it(tmp_path):
    run(["x", "read", "1"], tmp_path, Reader((1, envelope("x", "read", code="rate_limited"))))
    reset = lambda: gate.doctor(["--reset"], {"HERMES_HOME": str(tmp_path)}, clock=lambda: NOW)  # noqa: E731
    run(["hn", "search", "q"], tmp_path, Nested(reset, (1, envelope("hn", "search", code="rate_limited"))))
    assert set(state(tmp_path)["stops"]) == {"hn"}


@pytest.mark.parametrize("until", ["NaN", "Infinity", "-Infinity", "1e300", "true", "-5"])
def test_an_insane_pause_time_fails_closed_without_a_crash(tmp_path, until):
    folder = tmp_path / "cache" / gate.NAME
    folder.mkdir(parents=True)
    (folder / "state.json").write_text('{"stops": {"x": {"until": %s, "code": "rate_limited"}}}' % until,
                                       encoding="utf-8")
    reader = Reader()
    result, code = run(["hn", "search", "q"], tmp_path, reader)
    assert code == 2 and reader.calls == [] and result["error"]["code"] == "config"
    report, _ = gate.doctor([], {"HERMES_HOME": str(tmp_path)}, clock=lambda: NOW)
    assert report["state_file"] != "ok"


@pytest.mark.parametrize("value", ["Infinity", "NaN", "true", "1e400"])
def test_settings_take_finite_numbers_only(tmp_path, value):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / f"{gate.NAME}.json").write_text('{"timeout_seconds": %s}' % value, encoding="utf-8")
    reader = Reader((0, envelope("hn", "search", [item(1)])))
    result, _ = run(["hn", "search", "q"], tmp_path, reader)
    assert reader.calls[0]["timeout"] == gate.DEFAULTS["timeout_seconds"]
    assert any("timeout_seconds" in note for note in result["meta"]["notes"])


def test_an_unknown_channel_in_channels_off_is_reported(tmp_path):
    (tmp_path / f"{gate.NAME}.json").write_text('{"channels_off": ["twitter", "linkedin"]}', encoding="utf-8")
    result, _ = run(["hn", "search", "q"], tmp_path, Reader((0, envelope("hn", "search", [item(1)]))))
    assert any("twitter" in note for note in result["meta"]["notes"])


@pytest.mark.skipif(os.name == "nt", reason="file modes are POSIX")
def test_pause_file_and_folders_are_owner_only(tmp_path):
    run(["hn", "search", "q"], tmp_path, Reader((1, envelope("hn", "search", code="rate_limited"))))
    folder = tmp_path / "cache" / gate.NAME
    assert (folder / "state.json").stat().st_mode & 0o777 == 0o600
    assert folder.stat().st_mode & 0o777 == 0o700


def test_an_unwritable_state_folder_still_returns_the_answer(tmp_path):
    (tmp_path / "cache").mkdir(parents=True)
    (tmp_path / "cache" / gate.NAME).write_text("not a folder", encoding="utf-8")
    answer = envelope("hn", "search", [item(n, "x" * 500) for n in range(60)], code="rate_limited")
    result, code = run(["hn", "search", "q"], tmp_path, Reader((1, answer)))
    assert code == 1 and len(result["items"]) == 60
    notes = " ".join(result["meta"]["notes"])
    assert "pause" in notes and "not saved" in notes


# --- the reader process ----------------------------------------------------------------------

def test_the_reader_runs_from_the_skill_folder_without_bytecode(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        return gate.subprocess.CompletedProcess(cmd, 0, stdout=b"{}", stderr=b"")

    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    gate.run_reader(["hn", "search", "--", "q"], {"PATH": "/bin"}, 30)
    assert "-B" in seen["cmd"][:4]
    assert os.path.realpath(seen["cwd"]) == os.path.realpath(gate.SCRIPTS.parent)


def test_a_failure_while_shaping_the_answer_is_an_envelope(monkeypatch, capsys):
    def broken(result, args):
        raise KeyError("boom")
    monkeypatch.setattr(entry.views, "render", broken)
    web = lambda *a: (200, json.dumps({"hits": [], "nbHits": 0}).encode())  # noqa: E731
    code = entry.main(["hn", "search", "q", "--brief"], entry.Context(environ={}, transport=web, sleep=lambda s: None))
    result = json.loads(capsys.readouterr().out)
    assert code == 1 and result["error"]["code"] == "upstream_error"


# --- the pointer envelope and texts ----------------------------------------------------------

def test_the_pointer_to_a_large_answer_is_small_and_counts_zero_returned(tmp_path):
    failed = [{"input": str(n), "code": "not_found", "message": "gone " * 40} for n in range(200)]
    answer = envelope("x", "read", [item(n, "x" * 300) for n in range(80)], failed=failed, returned=80)
    result, _ = run(["x", "read", "1"], tmp_path, Reader((0, answer)))
    assert len(json.dumps(result).encode()) <= gate.DEFAULTS["inline_limit_bytes"]
    assert result["meta"]["returned"] == 0 and result["meta"]["items_in_file"] == 80
    saved = json.loads(open(result["meta"]["output_file"], encoding="utf-8").read())
    assert len(saved["meta"]["failed"]) == 200


def test_error_texts_name_read_py_not_the_upstream_command(tmp_path):
    answer = envelope("x", "read", code="usage", message="Read it alone with `rsrc x read <id>`",
                      failed=[{"input": "a", "code": "usage", "message": "use `rsrc x read` for that"}])
    result, _ = run(["x", "read", "1"], tmp_path, Reader((2, answer)))
    assert "`read.py x read <id>`" in result["error"]["message"]
    assert "`read.py x read`" in result["meta"]["failed"][0]["message"]


def test_doctor_notices_an_extra_file_of_any_kind_in_the_vendor_tree(tmp_path, monkeypatch):
    copy = tmp_path / "vendor"
    shutil.copytree(gate.VENDOR, copy, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(gate, "VENDOR", copy)
    assert gate.vendor_problems() == []
    (copy / "rsrc" / "channels" / "page.js").write_text("", encoding="utf-8")
    assert gate.vendor_problems() == ["extra: rsrc/channels/page.js"]
