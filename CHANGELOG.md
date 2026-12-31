# Changelog

All notable changes to hermes-social-reader. Dates are the release day; the version is the one in
`plugin.json`.

## 1.7.0 — 2027-01-01

- Monid (monid.ai), an optional second source on your own free key, `MONID_API_KEY` in Hermes' `.env`. Without the key
  everything works as in 1.6.1; `"monid": false` in the settings turns it off. How to get a key and what it means for your
  privacy: "The optional Monid key" in the README.
- Reddit reads again with the key: `reddit read` and `reddit list` go on to Monid when the archive fails, is paused or has
  nothing. **With the key set, Reddit links and names can go to Monid.** What the archive gave is kept.
- New actions, with the key only: `reddit search`, `youtube transcript`, `tiktok search`, `tiktok list`, `tiktok read` and
  `tiktok transcript`.
- No money is spent: only ten free tools are asked, each time with a price limit of 0. If a request cost anything all the
  same, the answer is an error and Monid stays off until `doctor --reset`.
- A pause in force is no longer made shorter by a call that ended later.
- `doctor` says whether the Monid key is set, without showing it.

## 1.6.1 — 2026-12-30

- Reddit: when the archive the plugin reads (Arctic Shift) is down, the error says so and asks to try again later.
  Before, an archive that redirected to itself, as it did on 2026-12-30, was taken for a refusal (`blocked`) and paused
  Reddit for six hours, so Reddit stayed closed even after the archive was back.
- README: a notice that reading Reddit does not work for now, because the archive is down.

## 1.6.0 — 2026-12-24

- A large saved answer can be read to its end. Besides the JSON file (`meta.output_file`, unchanged) the answer is saved
  as text in short lines, `meta.text_file`, and the skill sends the agent there: Hermes' `read_file` cuts every line at 2000
  characters, and the JSON is one line, so the agent saw only its start.
- Settings: when the settings file is there but cannot be read, or `channels_off`, `telegram_service` or
  `telegram_groups` has a wrong value, every call is a `config` error and no source is asked. Before, the defaults were
  used, which turned disabled sources on again. **If your file has such a value (`"false"` in quotes, `0`), correct it.** A
  file saved with a BOM is now read; a wrong number still falls back to its default with a note.
- `meta.partial` is true, and `meta.truncated` says why, whenever the reader knows it did not read everything: a Bluesky
  feed or a Telegram channel stopped by the request cap, an X thread or replies FxTwitter cut short, an X post read
  without its whole text, article or poll, a Reddit list cut by the archive's page, YouTube comments and feed entries
  that could not be read, a text the plugin itself cut at its limit.
- Telegram: a page of another channel is `url_mismatch`; before, its posts came back as the asked channel's.
- Bluesky: an owner's `!no-unauthenticated` label refuses their feed wherever on the page it stands; before, a small
  `--limit` could be filled before it was seen.
- Persian, Hindi and composed emoji keep their zero-width joiners; inside Latin, Greek and Cyrillic words they are still
  removed.
- A Reddit retry fits into `timeout_seconds` together with the first try. `x read` and `x replies` stop before the limit
  and return what they read, marked as partial; before, a long read was lost whole.
- Links: messages in topics of Telegram groups (`t.me/<group>/<topic>/<message>`), Habr's short `/p/<number>/`, and
  Reddit, Bluesky and Hacker News links without `https://`.
- The pause state is not written through a linked cache folder, like saved answers; Windows junctions count as links.
  `doctor` reports such a folder, unreadable settings and a damaged `vendor/manifest.json` instead of a traceback.
- `youtube search`: error messages no longer carry yt-dlp's advice about cookies.
- README: since Hermes 0.21.6 the skill of a plugin is listed in the agent's skill index; the text said it is not.

## 1.5.0 — 2026-12-21

- Public Telegram groups: `telegram read <group>` returns a group's latest messages, newest first (`--limit` 1-100,
  `--before`), through tg.i-c-a.su ([TelegramRSS](https://github.com/xtrime-ru/TelegramRSS), a third-party service),
  because Telegram has no web preview for groups. The service is asked only when the name's public page on t.me
  shows a group. About each author the plugin adds only a first name and a username; service messages and messages whose sender forbids
  copying are left out and counted; a group that forbids copying is not read. Names ending in "bot" are never sent to
  the service, which refuses them as bots and counts that toward a ban.
- Posts Telegram opens only in its app: their text comes from tg.i-c-a.su, one request per call for up to 100 post
  numbers, marked as such in the text, in `raw.text_from` and in a note; a text the service has only in part is
  marked as not complete. When the service is off, paused or does not have the post, it is as in 1.3.2.
- Two settings, `telegram_service` and `telegram_groups`, on by default; `false` turns each off.
- A refusal of tg.i-c-a.su pauses it alone (`telegram service`), never Telegram's web preview: a rate limit for what
  it asks and at least 10 minutes, a ban or another refusal for what it asks plus 25 hours.

## 1.4.0 — 2026-12-21

- `telegram comments`: a channel's post and its comments from Telegram's own discussion widget on t.me, without an
  account. Two requests; the post first, then its latest comments (`--limit` 1-100, default 20), oldest first, each
  with its author, date, link and the comment it answers. A link to one comment (`...?comment=<number>`) returns the
  comments around it. Comments turned off, or none yet, are said in a note. Telegram leaves authors' names out at times: the author is then null, and a note says so.
- `telegram read` refuses a link to a comment and names `telegram comments`; before, it returned the post without a word.
- `telegram read` of one message of a public group by its link names the person who wrote it as the author; before, it
  was the group.
- A post number too long to be one is a usage error, not an internal error.
- Canary: a control for Telegram comments; the job limit fits ten controls.

## 1.3.2 — 2026-12-21

- `telegram read` and `telegram search` no longer pass off a post Telegram opens only in its app ("rich messages") as
  read. Before, such a post came back as `[media the web preview does not show]` with `partial: false` and no note;
  now its text says `[post not shown: ...]`, `meta.partial` is true, `meta.truncated` is `post_text`, and a note
  names the posts.
- `telegram read` of one such post makes a second request, to the post's public page on t.me, and returns the start of
  its text (about 1000 characters) from the link preview, marked as such.

## 1.3.1 — 2026-12-19

- The banner (`docs/banner.png`, shown in the README and the catalog) names Habr. No code changes.

## 1.3.0 — 2026-12-19

- `habr read`: one Habr article with its comments, from the article's public page on habr.com (one request; the
  page carries the article and every comment). The article as plain text (headings, lists, quotes, code, table
  rows, links with their address, images and formulas named), cut by the gate at 60 000 characters; then
  `--limit` comment threads (0-100, default 20; 0: the article alone) by rating or newest first (`--sort`), each
  with up to `--replies` replies (0-10, default 3) in the thread's order. Deleted comments keep their place as
  `[deleted]`; about people only nicknames. A company blog's article moves to the company's address: that one move
  is followed after 10 s, as habr.com's robots.txt asks between requests.
- `habr list`: the latest articles of all Habr, a hub, a company blog or an author from Habr's RSS feeds, with a
  short teaser. Habr's search is not read.
- Canary: a Habr control; a run by hand only checks unless told to act on the issues; the job limit fits nine
  controls.

## 1.2.0 — 2026-12-19

- `youtube comments`: one video's open comments through your own yt-dlp (2025.11.12 or newer), no key and no
  cookies. The video first (the start of its description), then up to 100 comments in all, replies included,
  threads kept (a reply to a reply goes one level deeper). About a commenter only the @handle YouTube shows (no
  channel ID, link or picture); dates are days worked out from "3 years ago". Where YouTube asks a server's
  address to sign in, only this action pauses; search goes on.
- `bluesky feed` returns `--limit` posts when the author has them. Bluesky builds an author's threads page by
  page, so a small page came back short (3 asked, 2 returned) or without a thread of the author's own replies.
  The reader now asks for pages of at least 30 posts and reads on by the cursor, up to 3 requests; an error on a
  later page keeps the posts already read.

## 1.1.0 — 2026-12-19

- `bluesky read` (a post with its replies) and `bluesky feed` (an author's latest posts) from Bluesky's public
  API (public.api.bsky.app), without signing in. Posts of authors who asked not to be shown to people who are
  not signed in (`!no-unauthenticated`) are left out and counted; a requested one is refused.
- `reddit list`: a subreddit's latest posts from the Arctic Shift archive, removed and deleted posts left out
  and counted, with the date of the newest post (the archive lags about a day).
- `telegram read` (a public channel's latest posts, or one post) and `telegram search` (Telegram's own search of
  a channel) from channels' public web preview on t.me; at most 5 pages per call, one second apart.
- All new requests name this plugin in their User-Agent and never follow a redirect.
- The weekly canary checks Bluesky, Telegram and `reddit list` too (8 controls; job limit 65 minutes).

## 1.0.1 — 2026-12-19

- The README (en/ru/zh) and SKILL.md named Hermes 0.21 as the minimum; the plugin is checked from Hermes 1.0.0
  (CI validates and scans it on 1.0.0, 1.0.7 and main), as the catalog entry says.

## 1.0.0 — 2026-12-19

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
  fails with less than the first try, the first answer (with the post) is returned, and a refusal in the
  retry still pauses Reddit. A refused fallback (429, block) is reported as such; a working one marks the
  answer partial (`meta.truncated: comment_search`).
- After FxTwitter's rate limit, the rest of one `x read` goes to vxtwitter only and X is paused.
- Cleaning also covers Unicode tag characters, the Arabic letter mark, word joiners, lone surrogates, and
  `meta.notes`, `meta.failed`, `meta.rejected` and `error.message`; links and IDs are never cut.
- `pause_hours` above 720 is ignored; an odd vxtwitter record (date, media, handle) no longer breaks a read.
- X requests never follow a redirect (one hop, like Arctic Shift and LinkedIn).
- Without `HERMES_HOME`, the gate uses Hermes' own default: `%LOCALAPPDATA%\hermes` on Windows, `~/.hermes`
  elsewhere (Hermes on Windows does not export `HERMES_HOME` to terminal commands).
- A lone UTF-16 surrogate from a source no longer breaks the JSON output.
- A post rejected in a batch (`meta.rejected`) marks the answer partial. Results are never written or cleaned
  through a linked folder, and cleaning removes only files the plugin named. The short answer that points to a
  saved file also leaves a long input and attempt list in the file. `doctor` reports a file where the cache
  folder should be.
- The weekly canary reads the Reddit control with comments (a huge thread: the comment-search path).
- `meta.sources` (status per route), `meta.partial`; a read of one thing never answers ok with nothing.
- Weekly canary for HN, App Store, FxTwitter, vxtwitter and Arctic Shift.
- Reading code vendored by allow-list from research-sources at 9faa9c4 (MIT), pinned by SHA-256;
  its account, browser and self-update code is not included.
