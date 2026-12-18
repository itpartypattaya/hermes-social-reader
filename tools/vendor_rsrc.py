"""Copy the allow-listed files of research-sources into the skill's vendor tree, or check the tree.

No network: the input is a local clone of github.com/SamuelZ12/research-sources that has COMMIT.
Nothing in the clone is run or imported; files are read as bytes from its git object store.

    python tools/vendor_rsrc.py <clone>            write vendor/rsrc and vendor/manifest.json
    python tools/vendor_rsrc.py --check <clone>    compare the vendor tree with the clone (CI)
    python tools/vendor_rsrc.py --check            compare the vendor tree with manifest.json only

Three kinds of file:
  verbatim  byte-for-byte the upstream file;
  modified  the upstream file with the exact replacements in MODIFIED applied (each must match once);
  own       written in this repository (no upstream counterpart), listed so no other file can appear.
"""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "skills" / "social-reader" / "vendor"
MANIFEST = VENDOR / "manifest.json"
UPSTREAM = "SamuelZ12/research-sources"
COMMIT = "9faa9c450fbe6ddc69be2fa59d3aed3297959758"

VERBATIM = (
    "rsrc/__init__.py",
    "rsrc/channels/__init__.py",
    "rsrc/envelope.py",
    "rsrc/html_markdown.py",
    "rsrc/http.py",
    "rsrc/proc.py",
    "rsrc/views.py",
    "rsrc/channels/appstore.py",
    "rsrc/channels/hn.py",
    "rsrc/channels/linkedin.py",
    "rsrc/channels/reddit_archive.py",
    "rsrc/channels/youtube.py",
    "rsrc/channels/youtube_original.py",
    "rsrc/channels/x/record.py",
)

# fx.py imports two helpers from the cookie-based search module and the version from the self-update
# module; neither module is vendored. The helpers come from x_helpers.py (own), and the User-Agent
# names this plugin instead of the upstream project.
MODIFIED = {
    "rsrc/channels/x/fx.py": (
        ("from rsrc.channels.x.search import check_status, expand_links\n",
         "from rsrc.channels.x.x_helpers import USER_AGENT, check_status, expand_links\n"),
        ("from rsrc.update import installed\n", ""),
        ('HEADERS = {"user-agent": f"rsrc/{installed()} (+https://github.com/SamuelZ12/research-sources)"}\n',
         'HEADERS = {"user-agent": USER_AGENT}\n'),
    ),
}

OWN = (
    "rsrc/channels/x/__init__.py",
    "rsrc/channels/x/x_helpers.py",
)

# Upstream tests run against this plugin (tests/upstream/conftest.py says how), byte-for-byte, with the
# fixtures they read. Left out: tests of channels and backends this plugin does not ship, and tests that
# import them (see VENDORED.md).
TESTS_DIR = ROOT / "tests" / "upstream"
TESTS = ("test_appstore.py", "test_envelope.py", "test_hn.py", "test_html_markdown.py", "test_http.py",
         "test_proc.py", "test_x_fx.py", "test_x_replies.py", "test_x_thread.py", "test_youtube.py",
         "test_youtube_original.py")
FIXTURES = (
    "appstore/app.json", "appstore/count.json", "appstore/empty_feed.json", "appstore/mapstr.json",
    "appstore/mapstr_rss.json", "appstore/missing.json", "appstore/rows.json", "appstore/rss.json",
    "appstore/wiki.json", "appstore/xcode.json", "appstore/xcode_count.json", "appstore/xcode_rows.json",
    "appstore/xcode_rss.json", "appstore/zero.json", "hn_item.json", "hn_poll_item.json", "hn_poll_page.html",
    "hn_search.json", "login_wall.html", "x_fx_article.json", "x_fx_article_media.json",
    "x_fx_conversation.json", "x_fx_search_latest.json", "x_fx_status.json", "x_fx_status_reply.json",
    "x_fx_thread_missing.json", "x_fx_thread_reply.json", "x_fx_thread_series.json", "x_fx_thread_single.json",
    "x_syndication.json", "x_syndication_deleted.json", "x_syndication_long.json", "youtube_automatic.vtt",
    "youtube_meta_dubbed.json", "youtube_meta_uploaded.json", "youtube_search.jsonl",
    "youtube_search_lockup.json", "youtube_uploaded.vtt",
)
TESTS_OWN = ("conftest.py",)
# test_http.py's local server answered a POST without reading its body. Windows resets a socket closed with unread
# data (WinError 10053), so the client sometimes got a broken connection instead of the redirect: 61 of 400 runs on
# 19.12.2026, none of 400 with the body read. The fault is in the test's server, not in http.py; the assertions are
# unchanged.
MODIFIED_TESTS = {
    "tests/test_http.py": (
        ("            seen.append(self.path)\n",
         "            seen.append(self.path)\n"
         "            length = int(self.headers.get(\"Content-Length\") or 0)\n"
         "            if length:  # Windows resets a connection closed with an unread body\n"
         "                self.rfile.read(length)\n"),
    ),
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_paths() -> dict[str, str]:
    """Upstream path -> path under tests/upstream."""
    paths = {f"tests/{name}": name for name in TESTS}
    paths.update({f"tests/fixtures/{name}": f"fixtures/{name}" for name in FIXTURES})
    return paths


def blob(clone: Path, path: str) -> bytes:
    result = subprocess.run(["git", "-C", str(clone), "cat-file", "blob", f"{COMMIT}:{path}"],
                            capture_output=True, stdin=subprocess.DEVNULL, check=False)
    if result.returncode != 0:
        raise SystemExit(f"{clone}: cannot read {path} at {COMMIT}")
    return result.stdout


def upstream_bytes(clone: Path, path: str) -> bytes:
    """The file as committed at COMMIT (from the clone's object store: a Windows checkout with
    core.autocrlf has CRLF in its working tree, which is not what the upstream repository holds)."""
    return blob(clone, f"src/{path}")


def modify(path: str, data: bytes, table: dict = MODIFIED) -> bytes:
    text = data.decode("utf-8")
    for old, new in table[path]:
        if text.count(old) != 1:
            raise SystemExit(f"{path}: expected exactly one {old.strip()!r} upstream, found {text.count(old)}")
        text = text.replace(old, new)
    return text.encode("utf-8")


def test_bytes(clone: Path, path: str) -> bytes:
    """An upstream test file as it is kept here: byte-for-byte, or with its replacements in MODIFIED_TESTS."""
    data = blob(clone, path)
    return modify(path, data, MODIFIED_TESTS) if path in MODIFIED_TESTS else data


def expected_from_clone(clone: Path) -> dict[str, bytes]:
    files = {path: upstream_bytes(clone, path) for path in VERBATIM}
    files.update({path: modify(path, upstream_bytes(clone, path)) for path in MODIFIED})
    return files


def build_manifest(files: dict[str, bytes], clone: Path) -> dict:
    entries = {}
    for path in sorted([*VERBATIM, *MODIFIED, *OWN]):
        if path in OWN:
            entries[path] = {"kind": "own", "sha256": sha256((VENDOR / path).read_bytes())}
        elif path in MODIFIED:
            entries[path] = {"kind": "modified", "sha256": sha256(files[path]),
                             "upstream_sha256": sha256(upstream_bytes(clone, path))}
        else:
            entries[path] = {"kind": "verbatim", "sha256": sha256(files[path])}
    tests = {f"upstream/{local}": sha256(test_bytes(clone, path)) for path, local in sorted(test_paths().items())}
    tests_modified = {f"upstream/{test_paths()[path]}": {"upstream_sha256": sha256(blob(clone, path))}
                      for path in sorted(MODIFIED_TESTS)}
    return {"upstream": UPSTREAM, "commit": COMMIT, "files": entries, "tests": tests, "tests_modified": tests_modified}


def vendor_files() -> set[str]:
    return {p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


def check_tree(manifest: dict) -> list[str]:
    """Problems of the vendor tree against the manifest: a changed, missing or extra file."""
    problems = []
    listed = set(manifest["files"])
    for path, entry in sorted(manifest["files"].items()):
        target = VENDOR / path
        if not target.is_file():
            problems.append(f"missing: {path}")
        elif sha256(target.read_bytes()) != entry["sha256"]:
            problems.append(f"changed: {path}")
    extra = vendor_files() - listed - {"manifest.json", "VENDORED.md"}
    problems.extend(f"extra: {path}" for path in sorted(extra))
    tests = manifest.get("tests", {})
    for path, digest in sorted(tests.items()):
        target = TESTS_DIR.parent / path
        if not target.is_file():
            problems.append(f"missing test file: tests/{path}")
        elif sha256(target.read_bytes()) != digest:
            problems.append(f"changed test file: tests/{path}")
    present = {"upstream/" + p.relative_to(TESTS_DIR).as_posix() for p in TESTS_DIR.rglob("*")
               if p.is_file() and "__pycache__" not in p.parts}
    own = {f"upstream/{name}" for name in TESTS_OWN}
    problems.extend(f"extra test file: tests/{path}" for path in sorted(present - set(tests) - own))
    return problems


def write(clone: Path) -> None:
    files = expected_from_clone(clone)
    for path, data in files.items():
        target = VENDOR / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    for path, local in test_paths().items():
        target = TESTS_DIR / local
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(test_bytes(clone, path))
    missing_own = [path for path in OWN if not (VENDOR / path).is_file()]
    if missing_own:
        raise SystemExit(f"own files missing: {', '.join(missing_own)}")
    manifest = build_manifest(files, clone)
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    problems = check_tree(manifest)
    if problems:
        raise SystemExit("\n".join(problems))
    print(f"vendored {len(files)} files and {len(test_paths())} test files from {UPSTREAM}@{COMMIT[:12]}")


def check(clone: Path | None) -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    problems = []
    if manifest.get("commit") != COMMIT or manifest.get("upstream") != UPSTREAM:
        problems.append("manifest names another upstream or commit than this tool")
    expected_paths = set(VERBATIM) | set(MODIFIED) | set(OWN)
    if set(manifest["files"]) != expected_paths:
        problems.append("manifest lists other files than this tool's allow-list")
    if set(manifest.get("tests", {})) != {f"upstream/{local}" for local in test_paths().values()}:
        problems.append("manifest lists other test files than this tool's allow-list")
    if set(manifest.get("tests_modified", {})) != {f"upstream/{test_paths()[path]}" for path in MODIFIED_TESTS}:
        problems.append("manifest lists other modified test files than this tool")
    problems.extend(check_tree(manifest))
    if clone is not None:
        files = expected_from_clone(clone)
        for path, data in sorted(files.items()):
            target = VENDOR / path
            if target.is_file() and target.read_bytes() != data:
                problems.append(f"differs from upstream{' + replacements' if path in MODIFIED else ''}: {path}")
            entry = manifest["files"].get(path, {})
            if path in MODIFIED and entry.get("upstream_sha256") != sha256(upstream_bytes(clone, path)):
                problems.append(f"upstream_sha256 is stale: {path}")
        for path, local in sorted(test_paths().items()):
            target = TESTS_DIR / local
            if target.is_file() and target.read_bytes() != test_bytes(clone, path):
                problems.append(f"test file differs from upstream{' + replacements' if path in MODIFIED_TESTS else ''}: "
                                f"tests/upstream/{local}")
            entry = manifest.get("tests_modified", {}).get(f"upstream/{local}")
            if path in MODIFIED_TESTS and (entry or {}).get("upstream_sha256") != sha256(blob(clone, path)):
                problems.append(f"upstream_sha256 is stale: tests/upstream/{local}")
    for line in problems:
        print(line)
    print("vendor tree OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="compare instead of writing")
    parser.add_argument("clone", nargs="?", type=Path, help="local clone of the upstream repository")
    args = parser.parse_args(argv)
    if args.check:
        return check(args.clone)
    if args.clone is None:
        parser.error("writing needs the path of a local upstream clone")
    write(args.clone)
    return 0


if __name__ == "__main__":
    sys.exit(main())
