"""What the repository may contain.

Requirements:
- The vendored files are exactly the allow-list: verbatim files equal research-sources at the pinned commit,
  modified files equal the recorded digest, nothing else sits in vendor/ (tools/vendor_rsrc.py --check; with
  RSRC_CLONE set, against a clone of the upstream repository too).
- No account code anywhere in the repository: none of the exact markers of the cookie, browser and
  self-update code of research-sources.
- The vendored code reads no configuration or cookie file (no home directory, no XDG path, no cookie API).
- No import of Hermes core modules: private core names can change in any release.
- No compiled or binary files except the documentation images.
- The published text names no other skill or plugin: this plugin works on its own.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "skills" / "social-reader" / "vendor"
PRIVATE = {"CLAUDE.md", "HANDOFF.md", "plans", ".git", "__pycache__", ".pytest_cache", ".ruff_cache"}

sys.path.insert(0, str(ROOT / "tools"))
import vendor_rsrc  # noqa: E402


def published_files():
    """The files git would publish (tracked or not ignored), so a force-added cache or bytecode file is seen;
    outside a git checkout, every file but the private notes."""
    if (ROOT / ".git").exists():
        listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
                                check=True).stdout  # -z: names as they are, not quoted (Cyrillic, spaces)
        for line in sorted(set(filter(None, listed.split("\0")))):
            if (ROOT / line).is_file():
                yield Path(line)
        return
    for path in ROOT.rglob("*"):
        rel = path.relative_to(ROOT)
        if path.is_file() and not (set(rel.parts) & PRIVATE):
            yield rel


def text_of(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_vendor_tree_matches_the_manifest():
    assert vendor_rsrc.check(None) == 0


@pytest.mark.skipif(not os.environ.get("RSRC_CLONE"), reason="RSRC_CLONE (a clone of research-sources) not set")
def test_vendor_tree_matches_the_upstream_commit():
    assert vendor_rsrc.check(Path(os.environ["RSRC_CLONE"])) == 0


def test_the_check_notices_a_changed_vendored_file(tmp_path, monkeypatch):
    copy = tmp_path / "vendor"
    subprocess.run([sys.executable, "-c", "import shutil,sys; shutil.copytree(sys.argv[1], sys.argv[2])",
                    str(VENDOR), str(copy)], check=True)
    monkeypatch.setattr(vendor_rsrc, "VENDOR", copy)
    monkeypatch.setattr(vendor_rsrc, "MANIFEST", copy / "manifest.json")
    assert vendor_rsrc.check(None) == 0
    target = copy / "rsrc" / "http.py"
    target.write_bytes(target.read_bytes() + b"\n")
    (copy / "rsrc" / "extra.py").write_text("", encoding="utf-8")
    problems = vendor_rsrc.check_tree(vendor_rsrc.json.loads((copy / "manifest.json").read_text(encoding="utf-8")))
    assert "changed: rsrc/http.py" in problems and "extra: rsrc/extra.py" in problems


# Spelled in pieces so this file does not match itself.
ACCOUNT_MARKERS = re.compile("|".join([
    "AUTH" + "_TOKEN", r"\b" + "CT" + r"0\b", r"(?<![\w.])x\." + r"env\b", "webSocket" + "DebuggerUrl", "ego" + "-browser",
    r"pypi\." + "org", "remote" + "-debugging",
]))


def test_no_account_or_self_update_code_anywhere():
    hits = [f"{rel}:{n}" for rel in published_files() if rel.suffix not in (".png",)
            for n, line in enumerate(text_of(rel).splitlines(), 1) if ACCOUNT_MARKERS.search(line)]
    assert hits == []


# A configuration or cookie file is found through the home directory, an XDG variable or a cookie API.
# (The only file reads in the vendored code are of yt-dlp output in its own temporary directory.)
FILE_READERS = re.compile(r"XDG_|expanduser\(|Path\.home\(|\.config[/\\]|\.netrc|cookiejar|CookieJar|"
                          r"cookiefile|[\"']--cookies[\"']|cookies-from-browser")


def test_vendored_code_reads_no_config_or_cookie_file():
    hits = []
    for path in VENDOR.rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in FILE_READERS.finditer(line):
                if match.group(0) == "cookies-from-browser" and "--no-cookies-from-browser" in line:
                    continue
                hits.append(f"{path.relative_to(VENDOR)}:{n}: {line.strip()}")
    assert hits == []


CORE_IMPORT = re.compile(r"^\s*(?:from|import)\s+(?:hermes_cli|hermes_constants|agent|gateway|tools|run_agent|"
                         r"model_tools|cron|plugins)\b", re.M)


def test_no_hermes_core_imports():
    hits = [str(rel) for rel in published_files() if rel.suffix == ".py" and CORE_IMPORT.search(text_of(rel))]
    assert hits == []


def test_no_compiled_or_binary_files():
    bad = []
    for rel in published_files():
        if rel.suffix in (".pyc", ".pyo", ".zip", ".whl", ".tar", ".gz", ".so", ".dll", ".exe"):
            bad.append(str(rel))
        elif not (rel.parts[0] == "docs" and rel.suffix == ".png"):
            try:
                text_of(rel)
            except UnicodeDecodeError:
                bad.append(str(rel))
    assert bad == []


OTHER_TOOLS = re.compile(r"apify|video-watch|vpn-egress|holographic|hermes-dreaming|home-browser|last30days|"
                         r"bangsaray|\bMia\b|Мия", re.I)


def test_published_text_names_no_other_skill_or_plugin():
    hits = [str(rel) for rel in published_files()
            if rel.suffix in (".md", ".json", ".yml", ".yaml") and rel.parts[0] != "tests"
            and OTHER_TOOLS.search(text_of(rel))]
    assert hits == []
