# Changelog

All notable changes to hermes-social-reader. Dates are the release day; the version is the one in
`plugin.json`.

## 1.0.0 — unreleased

First release.

- Ten keyless actions: `hn search`, `hn read`, `x read`, `x thread`, `x replies`, `reddit read`,
  `appstore search`, `appstore read`, `linkedin read`, `youtube search`.
- The `read.py` gate: its own table of actions and flags, a rebuilt argument list, an isolated reader
  process with a short environment, per-source pauses after a refusal, one retry of an Arctic Shift
  timeout, large answers saved to files, `doctor`.
- Post text cleaned of invisible, bidirectional and control characters and terminal escapes; fields over
  8000 characters (comments: 6000) cut with a marker.
- `x read` falls back to X's embed endpoint and then vxtwitter for single posts.
- `reddit read` of a thread too large for Arctic Shift's comment tree (HTTP 422 "Timeout") falls back to
  the archive's comment search: the first 100 comments by time, ranked by score. If the gate's retry
  fails with less than the first try, the first answer (with the post) is returned.
- `meta.sources` (status per route), `meta.partial`; a read of one thing never answers ok with nothing.
- Weekly canary for HN, App Store, FxTwitter, vxtwitter and Arctic Shift.
- Reading code vendored by allow-list from research-sources at 9faa9c4 (MIT), pinned by SHA-256;
  its account, browser and self-update code is not included.
