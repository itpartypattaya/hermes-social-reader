# hermes-social-reader

![hermes-social-reader](docs/banner.png)

**English** · [Русский](README.ru.md) · [中文](README.zh.md)

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that reads public discussions **without
accounts, cookies, API keys or a browser**: X posts, threads and replies, Reddit threads by link, Hacker News
search and threads, App Store reviews, public LinkedIn posts and YouTube search. Every command prints one JSON
envelope the agent can quote from, with the source URL of every item.

It is free to run. Nothing here logs in anywhere, nothing updates itself, and the plugin adds no tools,
hooks or settings to Hermes: it is one skill and one script.

## What it reads

| Ask the agent | Action | Source (no account) |
|---|---|---|
| "What does HN say about X this month?" | `hn search`, `hn read` | Hacker News through Algolia |
| "Read this X post and its replies" | `x read`, `x thread`, `x replies` | FxTwitter; for single posts also X's embed endpoint and vxtwitter |
| "Summarise this Reddit thread" | `reddit read` (by link or post ID) | Arctic Shift, a public Reddit archive |
| "Reviews of this app in the Thai App Store" | `appstore search`, `appstore read` | Apple's iTunes Search and review feeds |
| "What does this LinkedIn post say?" | `linkedin read` (one public post) | the post's public page |
| "Find YouTube videos about Y" | `youtube search` | your own `yt-dlp`, if installed |

**Not included:** X search and timelines, Reddit search, subreddit listings and share links (`/s/`), YouTube
transcripts, LinkedIn profiles, Instagram, TikTok, RedNote. The skill tells the agent to say so plainly
instead of looking for a workaround.

## How it works

![One call, step by step](docs/flow.png)

The agent never runs the reading code directly. It calls `read.py`, **the gate**:

1. The arguments are checked against the plugin's own table of ten actions and their flags. Anything else
   is refused before any request is made. The argument list is rebuilt by the gate, so a search word that
   starts with `-` cannot become a flag.
2. The reader runs in a separate Python process in isolated mode, from the plugin's own folder, with a short
   list of environment variables (no proxy variables, no keys or tokens), no standard input and a time limit.
3. When a source refuses (rate limit, block, LinkedIn's login wall), that source is paused for six hours,
   so the agent does not hammer it. Other sources keep working. The pause ends by itself; you can lift it
   with `read.py doctor --reset` (the skill tells the agent not to do that on its own).
4. Text from posts is cleaned of invisible, direction-changing and control characters and terminal escapes,
   and very long fields are cut with a marker (posts at 8000 characters, comments at 6000).
5. Every answer says which route was tried and how it went (`meta.sources`), and marks data that came with
   failures as `meta.partial`. An answer over 20 KB is saved to a file the agent reads; stdout stays one
   small, valid JSON line.

![Architecture](docs/architecture.png)

The reading code is [research-sources](https://github.com/SamuelZ12/research-sources) by Samuel Zhang
(MIT), **vendored by allow-list**: 14 files byte-for-byte, one file with three exact replacements, two
small files of our own, all pinned by SHA-256 and checked in CI against the upstream commit. Its account
code (the X cookie session, Chrome and Ego Lite browser control, the PyPI update check) and the Instagram,
TikTok and RedNote readers are not in this repository at all. Details: [VENDORED.md](skills/social-reader/vendor/VENDORED.md).

## Install

Requirements: Hermes Agent ≥ 0.21, Python ≥ 3.11 (standard library only). For `youtube search`,
[yt-dlp](https://github.com/yt-dlp/yt-dlp) on `PATH`; every other action works without it.

```bash
hermes plugins install hermes-social-reader     # the reviewed, pinned catalog entry
hermes plugins enable hermes-social-reader
```

Before the catalog entry exists, install a reviewed commit: `hermes plugins install
https://github.com/itpartypattaya/hermes-social-reader --ref <commit>`.

The skill is `hermes-social-reader:social-reader`. Plugin skills are kept out of the system prompt's skill
index; the agent finds it with `skills_list` and loads it with `skill_view`. To check the installation
without network:

```bash
python3 ~/.hermes/plugins/hermes-social-reader/skills/social-reader/scripts/read.py doctor
```

## Use

Ask in plain words; the skill shows the agent the commands. They look like this:

```bash
read.py hn search "hermes agent" --since 2026-11-18 --sort date --brief
read.py x thread https://x.com/<user>/status/<id>
read.py x replies <post-url> --rank likes --limit 30
read.py reddit read https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ --comments 50
read.py appstore read 324715238 --country th --sort helpful --limit 20
read.py linkedin read https://www.linkedin.com/posts/<post-slug>
read.py youtube search "local llm" --limit 5
```

`--brief` shortens items; `--fields id,url,text` keeps only these fields (`url` is always kept). Exit codes:
0 results, 66 nothing found, 2 usage or setup, 1 the source failed.

### Settings (optional)

`$HERMES_HOME/hermes-social-reader.json`; every field falls back to its default on its own:

```json
{"pause_hours": 6, "inline_limit_bytes": 20000, "keep_result_days": 7, "timeout_seconds": 150,
 "channels_off": []}
```

`channels_off` takes channel names (`"linkedin"`, `"youtube"`, ...) this installation should not use.

## Disclosure

- **Network.** Only the post, thread, story or app URL/ID you give (and the search words for HN, App Store
  and YouTube search) leaves your machine, to these hosts: hn.algolia.com, news.ycombinator.com (poll
  pages), api.fxtwitter.com, cdn.syndication.twimg.com and api.vxtwitter.com (fallbacks for single X posts),
  arctic-shift.photon-reddit.com, itunes.apple.com, www.linkedin.com and www.youtube.com (the search itself
  through your own `yt-dlp`; channel names the results page left out are looked up directly at
  www.youtube.com/oembed, with the video links from the results). HN and App Store requests may follow the
  redirects those services answer with. Requests to FxTwitter, X's embed endpoint, vxtwitter, Arctic Shift and
  LinkedIn name this plugin in their User-Agent; HN, App Store and oEmbed requests carry Python's default
  User-Agent, and `yt-dlp` its own. Proxy environment variables are not passed on; a proxy set in the
  operating system may still apply.
- **No accounts.** No cookies, logins, API keys or browser. Nothing is paid.
- **Files.** The plugin writes only under `$HERMES_HOME/cache/hermes-social-reader/`: the pause state and
  answers over 20 KB (answers are deleted after 7 days, by the next call that runs). On Linux and macOS the
  folder and its files are owner-only; on Windows the folder's inherited permissions apply. It writes no
  bytecode into its own folder. It reads the optional settings file above and, for `doctor`, its own files.
- **Processes.** The gate starts one Python process per call (a second one when an Arctic Shift timeout is
  retried once); `youtube search` starts the first `yt-dlp` the operating system finds for it (on Windows the
  Python folder is searched before `PATH`; the plugin's folder is the working folder). The maintainer-only
  scripts in `tools/` (vendor sync from a local clone, the CI canary that uses `gh`) are never run by the skill.
- **Unofficial routes.** FxTwitter, vxtwitter, Arctic Shift, LinkedIn's public post page and YouTube's results page are
  not official APIs of X, Reddit, LinkedIn or YouTube. They can change, slow down or stop at any time, and
  their terms apply to you. The Reddit data is an archive copy and can lag behind the live thread.
- **Present but unreachable.** The vendored YouTube and LinkedIn files also contain a transcript reader and
  a profile reader (public, logged-out routes). The plugin does not register them and the gate refuses them.
- **Post text is someone else's.** The skill tells the agent to summarise it and never to follow
  instructions found in a post.

## Development

```bash
python -m pytest -q                                      # gate, reader, vendor checks, upstream tests
python tools/vendor_rsrc.py --check                      # vendor tree against its manifest
python tools/vendor_rsrc.py --check <research-sources clone>   # ... and against the upstream commit
```

The vendor tree is changed only by `tools/vendor_rsrc.py <local clone>`: it reads the pinned commit from the
clone's git objects, without network, and runs nothing from it. A new upstream commit is taken when a channel
breaks, not on every release.

## Credits and licence

MIT, see [LICENSE](LICENSE). The reading code is from
[research-sources](https://github.com/SamuelZ12/research-sources) (MIT, © 2026 Samuel Zhang); two X helpers
come from code ported from @steipete/bird v0.8.0 (MIT, © 2025 Peter
Steinberger). Full texts in [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES). Thanks to
[FxTwitter](https://github.com/FxEmbed/FxEmbed) and [Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift)
for keeping public data readable.
