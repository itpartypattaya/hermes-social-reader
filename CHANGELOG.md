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
- Reading code vendored by allow-list from research-sources at 9faa9c4 (MIT), pinned by SHA-256;
  its account, browser and self-update code is not included.
