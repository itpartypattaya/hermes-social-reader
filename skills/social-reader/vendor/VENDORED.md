# Vendored code

Source: [SamuelZ12/research-sources](https://github.com/SamuelZ12/research-sources) at commit
`9faa9c450fbe6ddc69be2fa59d3aed3297959758` (v0.5.0, 2026-12-15), MIT, Copyright (c) 2026 Samuel Zhang.
Licence texts: `LICENSE` and `THIRD_PARTY_NOTICES` at the repository root.

The tree below is made by `tools/vendor_rsrc.py <local clone>`, which reads the files from the clone's git
objects at that commit (no network, nothing in the clone is run). `manifest.json` records the SHA-256 of every
file; `tools/vendor_rsrc.py --check`, `read.py doctor` and the tests compare the tree with it, and CI compares
it with the upstream commit as well. No file here is edited by hand.

## Files

| Kind | Files |
|---|---|
| verbatim (byte-for-byte upstream) | `rsrc/__init__.py`, `rsrc/channels/__init__.py`, `envelope.py`, `html_markdown.py`, `http.py`, `proc.py`, `views.py`, `channels/appstore.py`, `channels/hn.py`, `channels/linkedin.py`, `channels/reddit_archive.py`, `channels/youtube.py`, `channels/youtube_original.py`, `channels/x/record.py` |
| modified | `channels/x/fx.py` — three exact replacements, listed in `tools/vendor_rsrc.py` (`MODIFIED`) |
| own | `channels/x/__init__.py`, `channels/x/x_helpers.py` |

### What was changed and why

- `channels/x/fx.py` imported two helpers from `x/search.py` (the logged-in X search) and its version from
  `update.py` (the PyPI update check). Neither module is shipped here. The helpers now come from
  `x_helpers.py`, and the User-Agent names this plugin
  (`hermes-social-reader/<version> (+github.com/itpartypattaya/hermes-social-reader)`) instead of
  research-sources, so that questions about the traffic reach this repository.
- `channels/x/x_helpers.py` holds `expand_links` and `check_status`, copied from `x/search.py`, where they sit
  among code ported from @steipete/bird v0.8.0 (MIT, Peter Steinberger; see `THIRD_PARTY_NOTICES`).
  `check_status` names no session cookie in its 401/403 text: `fx.py` calls it for HTTP 429 only.
- `channels/x/__init__.py` is a docstring: the upstream package file loads the cookie and browser backends.
- `channels/linkedin.py` and `channels/reddit_archive.py` stay verbatim. They send the User-Agent
  `research-sources`; the plugin's reader process (`scripts/socialreader/entry.py`) gives them a transport
  that replaces it with the plugin's own.

### Present but not reachable

`channels/youtube.py` also holds the video-details-and-transcript reader (yt-dlp with deno, local speech
recognition) and `channels/linkedin.py` the public profile reader. They are public, logged-out routes, kept
because the files stay byte-for-byte. The reader process does not register them, and the gate (`read.py`)
refuses any action outside its table before the reader starts.

## Not shipped

Upstream files left out: `cli.py`, `entry.py`, `check.py`, `checks.py`, `update.py`, `chrome.py`, `ego.py`,
`channels/reddit.py`, `channels/reddit_chrome.py`, `channels/ego_page.py`, `channels/instagram.py`,
`channels/tiktok.py`, `channels/rednote.py`, `channels/x/__init__.py` (replaced), `channels/x/auth.py`,
`channels/x/browser.py`, `channels/x/connection.py`, `channels/x/search.py`, `channels/x/timeline.py`,
`channels/x/timeline_ops.json` and every `*.js` page script. They hold the X cookie session and its file, the
Chrome and Ego Lite browser control, the PyPI update check, live Reddit through a browser and the
Instagram, TikTok and RedNote readers. The plugin replaces `cli.py` with its own reader process and
`channels/reddit.py` and `channels/x/__init__.py` with thin adapters (`scripts/socialreader/`) that call
`reddit_archive.read` and the FxTwitter functions of `fx.py` directly.

## Upstream tests

Copied byte-for-byte into `tests/upstream/` with the fixtures they read (SHA-256 in `manifest.json`, section
`tests`), except one exact replacement in `test_http.py` (`MODIFIED_TESTS` in `tools/vendor_rsrc.py`, upstream
SHA-256 in `tests_modified`): its local test server now reads a request's body before answering. Windows resets
a connection closed with an unread body (WinError 10053), so `test_requests_carrying_cookies_do_not_follow_redirects`
failed in about one run in six there; the fault was the test's server, not `http.py`, and the assertions are
unchanged. The tests: `test_appstore`, `test_envelope`, `test_hn`, `test_html_markdown`, `test_http`, `test_proc`,
`test_x_fx`, `test_x_replies`, `test_x_thread`, `test_youtube`, `test_youtube_original`. They run against the
plugin's reader process (`tests/upstream/conftest.py`). Deselected by name there: the 71 `youtube read` tests
(not an action here) and `test_requests_name_rsrc_in_the_user_agent` (the User-Agent names this plugin;
`tests/test_entry.py` checks it).

Not copied, with the reason:

| Upstream test | Why |
|---|---|
| `test_reddit_archive.py`, `test_reddit.py`, `test_reddit_chrome.py` | import `ego` / `channels.reddit` (browser code). This plugin's own Reddit code is tested in `tests/test_adapters.py`: link parsing (`parse_post`), the share-link and `--comments` refusals, and `reddit_archive.read` through the reader process against a faked network (a post, a comment link, HTTP 429 and 422). Upstream's archive edge cases (removed and deleted placeholders, galleries, orphan replies, malformed trees) are not re-tested here. `tests/test_gate.py` covers the gate's retry of an Arctic Shift 422 timeout; `tests/test_entry.py` the User-Agent |
| `test_x.py`, `test_x_auth.py`, `test_x_graphql.py`, `test_x_query_ids.py`, `test_x_browser*.py`, `test_x_chrome.py`, `test_x_timeline.py`, `test_x_windows.py` | the logged-in X search, timelines and browser backends |
| `test_linkedin.py` | imports `channels.check`; profile tests |
| `test_cli.py`, `test_contract.py`, `test_check.py`, `test_checks.py`, `test_portability.py` | the upstream CLI with every channel, `check`, browsers |
| `test_update.py`, `test_chrome.py`, `test_ego_advice.py` | update check, Chrome and Ego Lite |
| `test_instagram.py`, `test_tiktok.py`, `test_rednote.py`, `test_page_scripts.py`, `*.test.mjs` | channels not shipped |
