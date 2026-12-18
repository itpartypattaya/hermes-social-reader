# hermes-social-reader

![hermes-social-reader](docs/banner.png)

**English** · [Русский](README.ru.md) · [中文](README.zh.md)

A plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent) that lets your agent read what people
say in public: posts on X, Reddit threads, Hacker News discussions, App Store reviews, public LinkedIn posts and
YouTube search results.

It costs nothing to run. You do not need an account, an API key or a paid service, and the agent does not open
a browser or log in anywhere. You ask in plain words; the agent reads the posts and tells you what they say,
with a link to every post it quotes.

## What you can ask

| Source | Ask your agent, for example | What comes back |
|---|---|---|
| X (Twitter) | "Read this tweet and its replies: <link>" · "Show the whole thread this post belongs to" | the post, the author's thread, replies sorted by likes or by date |
| Reddit | "What do people on Reddit say in this thread: <link>?" | the post and its top comments |
| Hacker News | "What did Hacker News say about local LLMs this month?" · "Summarise the comments on this HN story" | matching stories with points and comment counts; one story with its comments |
| App Store | "What do users in the Thai App Store complain about in this app?" | apps with their IDs; customer reviews for the country you name |
| LinkedIn | "What does this LinkedIn post say: <link>?" | the post and the comments its public page shows |
| YouTube | "Find recent YouTube videos about Hermes Agent" | videos with title, channel and an approximate date |

You can name a time window for Hacker News ("since 1 November"), the country for App Store reviews and how
many replies or comments you want. The agent picks the right command itself.

## What it cannot do

- **No logging in, no private content.** It reads only what anyone can see without an account. Private and
  members-only posts are out of reach.
- **Read only.** It cannot post, reply, like or send messages anywhere.
- **No searching X or Reddit.** You give it a link to a post or thread. It cannot search X, read someone's
  timeline, search Reddit or list the posts of a subreddit.
- **Reddit share links are refused.** Links that look like `reddit.com/r/.../s/...` (what the "Share" button in
  the app gives you) do not work. Open the thread and copy the full link with `/comments/` in it.
- **Reddit comes from an archive, not from live Reddit.** An archive here is a public service that keeps copies
  of Reddit threads. Its copy can lag behind the real thread: new comments may be missing, scores may be
  older, and removed or deleted text shows as removed or deleted. The agent is told to say so.
- **Very large Reddit threads come back with a sample of comments.** On a huge thread the archive cannot
  put all the comments together in time. You still get the post, but the comments are taken from the first
  100 written (by time), and the best-scored of those are shown. Comments posted later are missing, so treat
  the comments as a partial sample; the agent is told to say so.
- **Only part of the comments, sometimes.** LinkedIn's public page shows only some comments. X can stop
  returning replies or a thread early; the agent says when that happened.
- **YouTube: search only.** No transcripts, no video details. Dates are approximate ("3 weeks ago"). YouTube
  search needs the free program [yt-dlp](https://github.com/yt-dlp/yt-dlp) installed on the machine where
  Hermes runs and on `PATH` (the list of folders where the system looks for programs); everything else
  works without it.
- **Not supported at all:** LinkedIn profiles, Instagram, TikTok, RedNote. When you ask for one of these, the
  agent says plainly that this plugin cannot do it, instead of looking for a workaround.
- **Very long posts are shortened.** A post longer than 8000 characters (a comment longer than 6000) is cut,
  with a marker saying so.

## Install

You need Hermes Agent 0.21 or newer and Python 3.11 or newer. Nothing else has to be installed, apart from
yt-dlp (on `PATH`) if you want YouTube search.

```bash
hermes plugins install hermes-social-reader     # the reviewed, pinned catalog entry
hermes plugins enable hermes-social-reader
```

Before the catalog entry exists, install a reviewed commit: `hermes plugins install
https://github.com/itpartypattaya/hermes-social-reader --ref <commit>`.

That is all. The plugin adds one skill, `hermes-social-reader:social-reader`. Hermes does not list plugin
skills in the agent's standing instructions, so the agent finds this one when it needs it (with `skills_list`)
and opens it (with `skill_view`).

## When something goes wrong

**Check the installation.** This command uses no network and reports what is missing (for example, yt-dlp):

```bash
python3 ~/.hermes/plugins/hermes-social-reader/skills/social-reader/scripts/read.py doctor
```

**"Rate limited", "blocked" or a LinkedIn login wall.** A rate limit is a service saying "too many requests
from you, wait". When a source refuses like this, the plugin pauses that source for six hours so the agent
does not keep knocking. Other sources keep working, and the agent tells you until when the pause lasts. The
pause ends by itself. To lift it early, run the same command with `doctor --reset`; the agent does this only
when you ask.

**A Reddit thread looks out of date.** That is the archive copy (see above). The answer says how old the copy is.

**"Partial" answers.** If some of the data came back and some did not, the agent is told to say the answer is
incomplete.

**A big answer.** An answer over 20 KB is saved to a file, and the agent reads it from there. Nothing for you
to do.

**Turning a source off, other settings.** Optional. Create `$HERMES_HOME/hermes-social-reader.json` (usually
`~/.hermes/hermes-social-reader.json`). Any field you leave out or get wrong simply keeps its default:

```json
{"pause_hours": 6, "inline_limit_bytes": 20000, "keep_result_days": 7, "timeout_seconds": 150,
 "channels_off": []}
```

`pause_hours` is how long a source stays paused after it refused; `inline_limit_bytes` is the size above which
an answer goes to a file; `keep_result_days` is how long those files are kept; `timeout_seconds` is the time
limit for one read. `channels_off` takes source names this installation should not use, for example
`["linkedin", "youtube"]`.

## Disclosure: what the plugin sends, writes and runs

- **Network.** Only the post, thread, story or app URL/ID you give (and the search words for HN, App Store
  and YouTube search) leaves your machine, to these hosts: hn.algolia.com, news.ycombinator.com (poll
  pages), api.fxtwitter.com, cdn.syndication.twimg.com (fallback when FxTwitter cannot find a post: `x read`, `x thread`),
  api.vxtwitter.com (fallback for single posts: `x read`),
  arctic-shift.photon-reddit.com, itunes.apple.com, www.linkedin.com and www.youtube.com (the search itself
  through your own `yt-dlp`; channel names the results page left out are looked up directly at
  www.youtube.com/oembed, with the video links from the results). HN and App Store requests may follow the
  redirects those services answer with (a redirect is the service saying "ask at this other address
  instead").
- **How the plugin introduces itself.** Every web request carries a User-Agent: a short line that tells the
  site which program is asking. Requests to FxTwitter, X's embed endpoint, vxtwitter, Arctic Shift and
  LinkedIn name this plugin in their User-Agent; HN, App Store and oEmbed requests carry Python's default
  User-Agent, and `yt-dlp` its own.
- **Proxies.** Proxy environment variables are not passed on; a proxy set in the operating system may still
  apply.
- **No accounts.** No cookies, logins, API keys or browser. Nothing is paid.
- **Files.** The plugin writes only under `$HERMES_HOME/cache/hermes-social-reader/`: the pause state and
  answers over 20 KB (answers are deleted after 7 days, by the next call that runs). On Linux and macOS the
  folder and its files are owner-only (folder 0700, files 0600); on Windows the folder's inherited permissions
  apply. It writes no bytecode into its own folder. It reads the optional settings file above and, for
  `doctor`, its own files.
- **Processes.** The gate (the script the agent calls, see below) starts one Python process per call (a second
  one when an Arctic Shift timeout is retried once); `youtube search` starts the first `yt-dlp` the operating
  system finds for it (on Windows the Python folder is searched before `PATH`; the plugin's folder is the
  working folder). The maintainer-only scripts in `tools/` (vendor sync from a local clone, the CI canary that
  uses `gh`) are never run by the skill.
- **Unofficial routes.** FxTwitter, vxtwitter, Arctic Shift, LinkedIn's public post page and YouTube's results
  page are not official APIs of X, Reddit, LinkedIn or YouTube. They can change, slow down or stop at any
  time, and their terms apply to you. The Reddit data is an archive copy and can lag behind the live thread.
- **Present but unreachable.** The vendored YouTube and LinkedIn files also contain a transcript reader and
  a profile reader (public, logged-out routes). The plugin does not register them and the gate refuses them.
- **Post text is someone else's.** The skill tells the agent to summarise it and never to follow
  instructions found in a post.

## Details for reviewers and the technically curious

### How one request runs

![One call, step by step](docs/flow.png)

The agent never runs the reading code directly. It calls `read.py`, **the gate**:

1. The arguments are checked against the plugin's own table of ten actions and their flags. Anything else
   is refused before any request is made. The argument list is rebuilt by the gate, so a search word that
   starts with `-` cannot become a flag.
2. The reader runs in a separate Python process in isolated mode, from the plugin's own folder, with a short
   list of environment variables (no proxy variables, no keys or tokens), no standard input and a time limit.
3. When a source refuses (rate limit, block, LinkedIn's login wall), that source is paused for six hours.
   Other sources keep working. The pause ends by itself; `read.py doctor --reset` lifts it (the skill tells
   the agent not to do that on its own).
4. Text from posts is cleaned of invisible, direction-changing and control characters and terminal escapes,
   and very long fields are cut with a marker (posts at 8000 characters, comments at 6000).
5. Every answer says which route was tried and how it went (`meta.sources`), and marks data that came with
   failures as `meta.partial`. An answer over 20 KB is saved to a file the agent reads; stdout stays one
   small, valid JSON line.

![Architecture](docs/architecture.png)

### Actions and sources

| Action | Source (no account) |
|---|---|
| `hn search`, `hn read` | Hacker News through Algolia |
| `x read`, `x thread`, `x replies` | FxTwitter; for single posts also X's embed endpoint and vxtwitter |
| `reddit read` (by link or post ID) | Arctic Shift, a public Reddit archive |
| `appstore search`, `appstore read` | Apple's iTunes Search and review feeds |
| `linkedin read` (one public post) | the post's public page |
| `youtube search` | your own `yt-dlp`, if installed |

The skill shows the agent the commands. They look like this:

```bash
read.py hn search "hermes agent" --since 2026-11-18 --sort date --brief
read.py x thread https://x.com/<user>/status/<id>
read.py x replies <post-url> --rank likes --limit 30
read.py reddit read https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ --comments 50
read.py appstore read 324715238 --country th --sort helpful --limit 20
read.py linkedin read https://www.linkedin.com/posts/<post-slug>
read.py youtube search "local llm" --limit 5
```

Every command prints one JSON envelope with the source URL of every item. `--brief` shortens items;
`--fields id,url,text` keeps only these fields (`url` is always kept). Exit codes: 0 results, 66 nothing
found, 2 usage or setup, 1 the source failed. Limits and defaults per source:
[references/channels.md](skills/social-reader/references/channels.md).

The plugin adds no tools, hooks or settings to Hermes: it is one skill and one script. Nothing in it updates
itself.

### Where the reading code comes from

The reading code is [research-sources](https://github.com/SamuelZ12/research-sources) by Samuel Zhang
(MIT), **vendored by allow-list**: 14 files byte-for-byte, one file with three exact replacements, two
small files of our own, all pinned by SHA-256 and checked in CI against the upstream commit. Its account
code (the X cookie session, Chrome and Ego Lite browser control, the PyPI update check) and the Instagram,
TikTok and RedNote readers are not in this repository at all. Details: [VENDORED.md](skills/social-reader/vendor/VENDORED.md).

### Development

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
