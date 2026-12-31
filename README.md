# hermes-social-reader

![hermes-social-reader](docs/banner.png)

**English** · [Русский](README.ru.md) · [中文](README.zh.md)

A plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent) that lets your agent read what people
say in public: posts on X, Reddit threads and subreddits, Hacker News discussions, Habr articles with their
comments, Bluesky posts, public Telegram channels, comments on their posts and public Telegram groups, App Store reviews, public LinkedIn posts, YouTube search results and comments on a YouTube video. With a free key of your own it also reads TikTok, searches Reddit and gets the words spoken in YouTube and TikTok videos.

You do not need an account, an API key or a paid data service for the first group, and the agent does not
open a browser or sign in anywhere. The second group needs a [free Monid key](#the-optional-monid-key). You ask in plain words; the agent reads the posts, summarizes or quotes
them, and links to every post it quotes.

## What you can ask

> **Without a Monid key Reddit does not work for now (January 1, 2027).** The public archive the plugin reads Reddit from, Arctic Shift,
> is down, and [its author](https://github.com/ArthurHeitmann/arctic_shift/issues/99) has not said when it will be back.
> With a [free Monid key](#the-optional-monid-key) Reddit is read through Monid. The other sources are not affected.

| Source | Ask your agent, for example | What comes back |
|---|---|---|
| X (Twitter) | "Read this post and its replies: [link]" · "Read the author's own thread: [link]" | one or more posts (long X articles and polls included), the author's own thread, replies sorted by likes or by date |
| Reddit | "What do people on Reddit say in this thread: [link]?" · "Read this comment and the replies to it: [link]" · "What has r/Pattaya been posting about lately?" | the post and its highest-scored comments; for a comment link, that comment and its replies; a subreddit's latest posts |
| Bluesky | "Read this Bluesky post and its replies: [link]" · "What has [handle] posted on Bluesky lately?" | the post with its replies; an author's latest posts, reposts marked |
| Telegram | "What has the [channel] Telegram channel posted this week?" · "Find posts about visas in [channel]" · "Read this post: [t.me link]" · "What do people say in the comments under it?" · "What are people discussing in the [group] chat?" | a public channel's latest posts, posts with your words, one post, or a post with its comments; a public group's latest messages |
| Habr | "Summarize this Habr article and what the comments argue about: [link]" · "What's new in the Python hub on Habr?" | the article as text with its top comment threads; the latest articles of all Habr, a hub, a company blog or an author |
| Hacker News | "What did people on Hacker News say this month about running AI models on their own computer?" · "Summarize the comments on this Hacker News post: [link]" | matching posts with points and comment counts; one post with its comments |
| App Store | "Read the latest reviews of [app name or App Store link] in the Thai App Store. What do users complain about most?" | user reviews, newest or most helpful, for the country you name; apps found by name |
| LinkedIn | "What does this LinkedIn post say: [link]?" | the post and the comments its public page shows |
| YouTube | "Find recent YouTube videos about Hermes Agent" · "What do people say in the comments of this video: [link]?" | a list of videos with title, channel and an approximate date; one video's comments with their replies |
| Reddit search (Monid key) | "What have people written on Reddit about visa runs this month?" | posts with your words from all of Reddit, for a day, a week, a month, a year or all time |
| TikTok (Monid key) | "Find TikToks about Pattaya with the most likes" · "What has @[name] posted on TikTok?" · "What do people say under this TikTok: [link]?" | videos with captions and counts; an account's latest videos; one video with up to 20 comments |
| Transcripts (Monid key) | "What is this YouTube video about: [link]?" · "What do they say in this TikTok: [link]?" | the words spoken in the video, as text |

You can also say how many results, reviews, replies or comments you want (on LinkedIn you get what its public
page shows), a time window for Hacker News ("since 1 November") and the App Store country. Without a country,
reviews come from the country in the App Store link, otherwise from the US store. The agent picks the right
command itself.

## What it cannot do

- **No signing in, no private content.** It reads only what anyone can see without an account. Private and
  members-only posts are out of reach.
- **Read only.** It cannot post, reply, like or send messages anywhere.
- **No searching X or Bluesky, and Reddit only with a Monid key.** On X you give it a link to a post or a thread; it cannot search X or
  read all the posts on someone's profile. On Reddit it reads a thread by its link or the latest posts of a
  subreddit (a Reddit community). On Bluesky it reads a post or an author's latest posts,
  but cannot search.
- **Reddit share links are refused.** Links that look like `reddit.com/r/.../s/...` (what the "Share" button in
  the Reddit app gives you) do not work. Open such a link in a browser and copy the full address with
  `/comments/` in it from the address bar.
- **Without a Monid key Reddit comes from an archive, not from live Reddit.** An archive here is a public service that keeps copies
  of Reddit threads. Its copy can lag behind the real thread: new comments may be missing, scores may be
  older, and removed or deleted comments are marked as such. The answer says how old the copy is. A
  subreddit's list is about a day behind Reddit, and posts the archive marks as removed are left out, so on
  busy subreddits you may get fewer posts than you asked for; the answer says how many were left out.
- **Bluesky and Telegram, as someone who is not signed in.** Some Bluesky users ask not to be shown to people
  who are not signed in; the plugin respects that, so some replies (in busy threads, many) are left out, and
  the answer says how many. Telegram: public channels whose owners keep the web preview on, and public groups
  (see below); private channels and groups and invite links do not work. A channel read goes back at most about
  100 posts per request.
- **Telegram through a third-party service, on by default.** Public groups, and the text of posts Telegram's web
  preview does not show, come from tg.i-c-a.su: a free service run by one person
  ([TelegramRSS](https://github.com/xtrime-ru/TelegramRSS), MIT) that reads public Telegram with its own account.
  The plugin asks it only after t.me, one request per question, nothing in the background and no media. Its copy
  can lag behind or differ from Telegram, and the answer says which texts came from it. If it refuses, the plugin
  leaves it alone for a while (at least 10 minutes; after a block, more than a day) and goes on with t.me alone.
  About the author of each message the plugin adds only the first name and the username (the messages themselves
  may name other people); messages whose sender forbids copying, and groups that forbid it, are not read. Search inside a group is not supported. Names ending in
  "bot" are never sent to the service (it takes them for bots and blocks the asker), so such groups are not read. Either part can
  be turned off in the settings below (`telegram_service`, `telegram_groups`).
- **Telegram comments: the latest 100 at most.** Under one post of a channel, when its comments are open on the web. The
  answer says how many there are in all. An older comment opens by its own link, together with those around it. About each
  commenter the agent gets the name and the username Telegram shows, nothing else.
- **Habr: articles, comments and feeds, no search.** The agent reads one article from its public page, with the
  comment threads you ask for (20 by default, by rating or newest first, three replies under each), and the
  latest articles of all Habr, a hub, a company blog or an author from Habr's RSS feeds. About people only
  nicknames. Habr's search, Q&A and Career are not read. Habr asks robots to wait 10 seconds between requests:
  when an article has moved to its company blog's address, the plugin waits that long before the second request
  (separate reads are not spaced out: ask for one article at a time).
  An article over 60 000 characters is cut. Habr's texts are for personal, non-commercial reading with the
  author's name and the link kept.
- **Some Telegram posts come from the service, or only their start.** Posts Telegram opens only in its app (its
  "rich messages") are not in the web preview. Their text comes from tg.i-c-a.su (above), marked as such; one
  request covers up to 100 post numbers, and the service sometimes has only part of a post, which is marked as not
  complete. When the service is off, paused or does not have the post, one post read by its link gives the start of
  the text, about 1000 characters, from the post's link preview, without links and formatting; in a channel's
  latest posts and in a search the answer names the posts that were not read. The answer is marked as partial
  whenever a text is missing or not complete.
- **Very large Reddit threads come back with a sample of comments.** When the archive cannot load a huge
  discussion in time, you still get the post, but the comments are taken from the first 100 posted, and the
  highest-scored of those are shown (50 by default). Comments posted later are missing, so the answer is
  marked as partial and the agent tells you the comments are a sample.
- **Only part of the comments, sometimes.** LinkedIn's public page shows only some comments. X can stop
  returning replies or a thread early; the agent says when that happened.
- **YouTube: search and comments; transcripts only with a Monid key.** Search gives a list of videos; for one video the agent
  reads up to 100 comments in all, replies included, and the start of the video's description. About each
  commenter it gets the @handle YouTube shows, with no channel ID, link or picture. Dates are approximate
  ("3 weeks ago"), likes are rounded by YouTube ("1.2K"), and YouTube does not say how many comments there are in
  all. From a server or a data centre YouTube may ask to sign in before showing comments: the agent then says so
  and does not try again for a while, while search goes on. From a home connection it works. Both need the free
  program [yt-dlp](https://github.com/yt-dlp/yt-dlp) (2025.11.12 or newer for comments) installed on the machine
  where Hermes runs and on `PATH` (the list of folders where the system looks for programs); everything else works
  without it.
- **Not supported at all:** LinkedIn profiles, Instagram, RedNote (Xiaohongshu), search inside a Telegram group, Habr search. When you ask for one
  of these, the agent says plainly that this plugin cannot do it, instead of looking for a workaround.
- **Very long texts are shortened.** A post or X article longer than 8000 characters (a Habr article longer than
  60 000, a transcript longer than 100 000, a comment longer than 6000) is cut, with a marker saying so; a very long article is not read whole.

## Install

You need Hermes Agent 1.0.0 or newer and Python 3.11 or newer. Nothing else has to be installed, apart from
yt-dlp (on `PATH`, 2025.11.12 or newer) if you want YouTube search and comments.

Once the plugin is in the Hermes plugin catalog, run these two commands on the machine where Hermes runs:

```bash
hermes plugins install hermes-social-reader     # the reviewed, pinned catalog entry
hermes plugins enable hermes-social-reader
```

Before the catalog entry exists, install a reviewed commit: `hermes plugins install
https://github.com/itpartypattaya/hermes-social-reader --ref <commit>`. Here `<commit>` is the commit ID
(hash) or release tag you trust, taken from the repository page.

That is all; there is nothing to set up. To try it, ask your agent: "Find three Hacker News posts about
community events and give me the links."

## The optional Monid key

[Monid](https://monid.ai) is a third-party service (USA) that reads social sites for programs and has free tools. The plugin
works without it. With your own free key you get TikTok, Reddit search and transcripts, and `reddit read` and `reddit list`
go to Monid when the archive fails or has nothing.

1. Make an account at monid.ai. Do not link a card and do not top up: the plugin never needs money.
2. Create an API key with the single right `runs:create`.
3. Put it into Hermes' `.env` file (`~/.hermes/.env`, on Windows `%LOCALAPPDATA%\hermes\.env`) as `MONID_API_KEY=...` and
   restart Hermes. Do not send the key to the agent in a chat.

What to know before you do:

- **With the key set, your Reddit links and names can go to Monid**, along with what you ask of TikTok, Reddit search and
  transcripts. Monid keeps the requests while your account is open. To stop this, remove the key or set `"monid": false`.
- **Money.** The plugin asks only ten free tools and puts a price limit of 0 into every request. If a request cost something
  all the same, the plugin drops it, stops asking Monid and tells you. The surest protection is a balance you never topped up.
- **The key is visible to commands your agent runs in the terminal.** That is how Hermes gives a key to a skill. A key with one
  right and an account without money leave little to lose.
- **Limits are Monid's:** 50 requests an hour and 200 a day on social sites, shared by everything on your account. A Reddit
  thread takes up to 5 requests, so 10 threads an hour or more. When they are used up, the agent says when to try again.
- **Reddit through Monid is not quite the original.** A post's text can arrive as a machine translation into English, sometimes
  cut without a mark; long texts are cut at 1000 characters; often fewer comments come than the thread has. The answer says so.
- **It may stop.** Monid can change its free tools at any time, and it reads the sites through unofficial routes. Its terms
  forbid giving your key to others.

## When something goes wrong

**"This needs the user's own free Monid key".** You asked for something only Monid reads. If the key is already in `.env`,
restart Hermes and start a new chat. `doctor` (below) shows whether the plugin sees it.

**Check the installation.** Ask your agent to check the social-reader installation, or run this check
yourself in a terminal (use `python` instead of `python3` if that is what your system calls it). It uses no
network and shows what is missing, such as yt-dlp, and which sources are paused:

```bash
python3 ~/.hermes/plugins/hermes-social-reader/skills/social-reader/scripts/read.py doctor
```

**"Rate limited", "blocked", or LinkedIn asks you to sign in.** A rate limit is a service saying "too many
requests from you, wait". When a source refuses like this, the plugin pauses that source, for six hours by
default, so the agent does not keep knocking. Other sources keep working, and the agent tells you when the
pause ends. On X, a FxTwitter rate limit pauses every X action, even if a fallback route still read the post
that time; other FxTwitter errors pause nothing. When YouTube asks a server to sign in before showing comments,
only `youtube comments` pauses; YouTube search keeps working. The pause ends by itself. To lift it early, ask your agent to
reset it (it never does so on its own), or run the command above with `doctor --reset`. A reset clears only
the plugin's pause: the service may still refuse.

**A Reddit thread looks out of date.** That is the archive copy (see above). The answer says how old the copy is.

**"Partial" answers.** If some posts or comments came back and others did not, the answer is marked as partial
and the agent tells you it is incomplete. The same goes for a feed, thread or list the source cut short and for a text
that is not whole. Try again later, or ask for the missing link on its own.

**Turning a source off, other settings.** Optional. Create `~/.hermes/hermes-social-reader.json` (on Windows
`%LOCALAPPDATA%\hermes\hermes-social-reader.json`; or `$HERMES_HOME/hermes-social-reader.json`, if Hermes keeps its
files in another folder). Any field you leave
out keeps its default, and so does a wrong number (the answer says so). If the file cannot be read, or one of the four
settings that turn a source off has a wrong value, the plugin asks no source and says what to correct:

```json
{"pause_hours": 6, "inline_limit_bytes": 20000, "keep_result_days": 7, "timeout_seconds": 150,
 "channels_off": [], "telegram_service": true, "telegram_groups": true, "monid": true}
```

- `pause_hours`: how long a source stays paused after it refused. A value above 720 (30 days) is ignored.
- `inline_limit_bytes`: a read result larger than this many bytes is saved to a file, which the agent reads
  (as text; the same answer is saved next to it as JSON).
- `keep_result_days`: how many days those files are kept.
- `timeout_seconds`: the time limit for one read, a Reddit retry included. Keep it below the time Hermes gives a terminal
  command (180 seconds by default), or Hermes stops the plugin first and the answer is lost.
- `channels_off`: sources this installation should not use. Valid names: `"hn"`, `"x"`, `"reddit"`,
  `"appstore"`, `"linkedin"`, `"youtube"`, `"bluesky"`, `"telegram"`, `"habr"`, `"tiktok"`; for example `["linkedin", "youtube"]`.
- `telegram_service`: `false` stops asking tg.i-c-a.su for the text of posts Telegram's web preview does not show.
- `telegram_groups`: `false` stops reading public Telegram groups' latest messages (they are read only through
  tg.i-c-a.su). One message of a group by its link is still read, from its public page on t.me.
- `monid`: `false` stops asking Monid even when a key is set.
  These three take only `true` or `false`, without quotes: any other value is an error.

## Disclosure: what the plugin sends, writes and runs

- **Network.** What leaves your machine: the public link or ID you give (of a post, thread, HN story or app),
  a subreddit's name, a Bluesky handle or DID, a Telegram channel's or group's name, post, message and comment number, search words (for HN,
  App Store, YouTube and Telegram search), the ID of a YouTube video whose comments you ask for, a Habr article's
  number and language or the alias of a Habr hub, company blog or author and the feed's language, and the options
  of the request, such as the App Store country, a date range or how many posts; to fill in YouTube channel
  names, also the video links from the search results. With a Monid key also your Reddit and TikTok search words, a TikTok
  account's name or a video's link, the ID and language of a YouTube video whose words you ask for, and the key itself, to
  Monid only.
  It goes only to these hosts: hn.algolia.com, news.ycombinator.com (poll pages), api.fxtwitter.com,
  cdn.syndication.twimg.com (X's public embed endpoint; fallback when FxTwitter cannot find a post: `x read`,
  `x thread`, `x replies`), api.vxtwitter.com (fallback for single posts: `x read`),
  arctic-shift.photon-reddit.com, public.api.bsky.app (Bluesky's public API, read without signing in), t.me
  (Telegram channels' public web preview, a post's public page and its comments widget, the public page of a name
  that has no preview, to tell a group from other names), tg.i-c-a.su (TelegramRSS, a third-party service: a
  channel's or group's name and post numbers, only for posts the web preview does not show and for public groups;
  turned off with `telegram_service` and `telegram_groups`), habr.com (articles' public pages and RSS feeds), api.monid.ai (only with your key: Reddit, TikTok and transcripts), itunes.apple.com,
  www.linkedin.com and www.youtube.com (search and comments
  through your own `yt-dlp`: for comments it opens the video's page and asks YouTube's own web API on
  www.youtube.com for the video and its comment pages, and skips the video streams; channel names the results page left out are looked up directly at
  www.youtube.com/oembed, with the video links from the results). HN, App Store and YouTube oEmbed requests may follow
  the redirects those services answer with (a redirect is the service saying "ask at this other address
  instead"); requests to X's hosts, Arctic Shift, Bluesky, Telegram, tg.i-c-a.su, Monid and LinkedIn never follow one. Habr requests
  follow only Habr's move of an article to its company blog's address on habr.com, after waiting 10 seconds, as
  habr.com's robots.txt asks between requests.
- **How the plugin introduces itself.** Every web request carries a User-Agent: a short line that tells the
  site which program is asking. Requests to FxTwitter, X's embed endpoint, vxtwitter, Arctic Shift, Bluesky,
  Telegram, tg.i-c-a.su, Habr, Monid and LinkedIn name this plugin in their User-Agent; HN, App Store and oEmbed requests carry Python's default
  User-Agent, and `yt-dlp` its own.
- **Proxies.** Proxy environment variables are not passed on; a proxy set in the operating system may still
  apply.
- **No accounts.** No cookies, logins or browser. The only key is the optional `MONID_API_KEY`, taken from the environment
  Hermes gives the script; it is not written anywhere or shown. Nothing is paid.
- **Files.** The plugin writes only under `$HERMES_HOME/cache/hermes-social-reader/`: the pause state and
  read results over 20 KB (the default `inline_limit_bytes`), which can hold the names and words of the people
  whose posts, comments or group messages were read. A saved result is deleted after 7 days (the
  default `keep_result_days`), by the next call that runs. On Linux and macOS the folder and its files are
  owner-only (folder 0700, files 0600); on Windows the folder's inherited permissions apply. It writes no
  Python bytecode (`.pyc` cache files) into its own folder. It reads the optional settings file above and, for
  `doctor`, its own files.
- **Processes.** The gate (the script the agent calls, see below) starts one Python process per call, and a
  second one when it retries once after an Arctic Shift timeout; `youtube search` and `youtube comments` start the first `yt-dlp`
  the operating system finds for it (on Windows the Python folder is searched before `PATH`; the plugin's
  folder is the working folder). The maintainer-only scripts in `tools/` (vendor sync from a local clone, the
  CI canary that uses `gh`) are never run by the skill.
- **Unofficial routes.** FxTwitter, vxtwitter, Arctic Shift, LinkedIn's public post page, Telegram channels'
  web preview and comments widget, tg.i-c-a.su (a private service run by one person, which may change or close), Monid (a company's service that reads Reddit, TikTok and YouTube its own way), Habr's article pages (the plugin reads the data the page carries for the browser) and YouTube's
  pages read by `yt-dlp` (search results, a video's page and comments) are not official APIs of X, Reddit, LinkedIn, Telegram, Habr or YouTube. They can change, slow down or stop at any
  time, and their terms apply to you. The Reddit data is an archive copy and can lag behind the live thread.
- **Present but unreachable.** The vendored files (copied in from the upstream project, see below) for YouTube
  and LinkedIn also contain a transcript reader and a profile reader (public, logged-out routes). The plugin
  does not register them and the gate refuses them.
- **Post text is someone else's.** The skill tells the agent to summarize or quote it and never to follow
  instructions found in a post.

## Details for reviewers and the technically curious

### How one request runs

![One call, step by step](docs/flow.png)

The agent never runs the reading code directly. It calls `read.py`, **the gate**:

1. The arguments are checked against the plugin's own table of twenty-five actions and their flags. Anything else
   is refused before any request is made. The argument list is rebuilt by the gate, so a search word that
   starts with `-` cannot become a flag.
2. The reader runs in a separate Python process in isolated mode, from the plugin's own folder, with a short
   list of environment variables (no proxy variables; the Monid key only for the actions that can ask Monid), no standard
   input and a time limit.
3. Refusals (rate limit, block, LinkedIn's sign-in wall) pause that source, for six hours by default; other
   sources keep working. A block of `youtube comments` pauses only that action, not YouTube search. `read.py doctor --reset` lifts the pauses; the skill tells the agent to run it only
   when the user asks.
4. Text from posts is cleaned of invisible, direction-changing and control characters and terminal escapes,
   and very long fields are cut with a marker (posts at 8000 characters, a Habr article at 60 000, a transcript at
   100 000, comments at 6000).
5. Every answer says which route was tried and how it went (`meta.sources`), and marks data that came with
   failures as `meta.partial`. An answer over the size limit is saved to a file the agent reads; stdout stays
   one small, valid JSON line.

![Architecture](docs/architecture.png)

Not on the diagram: tg.i-c-a.su, the third-party service Telegram reads also use (see the disclosure above).

### Actions and sources

| Action | Source (no account, except Monid) |
|---|---|
| `hn search`, `hn read` | Hacker News through Algolia |
| `x read`, `x thread`, `x replies` | FxTwitter; X's embed endpoint as a fallback; for `x read` also vxtwitter |
| `reddit read` (by link or post ID), `reddit list` (a subreddit's latest posts) | Arctic Shift, a public Reddit archive; then Monid, with your key |
| `reddit search`, `youtube transcript`, `tiktok search`, `tiktok list`, `tiktok read`, `tiktok transcript` | Monid, with your key |
| `bluesky read`, `bluesky feed` | Bluesky's public API (public.api.bsky.app), without signing in |
| `telegram read`, `telegram search` | public channels' web preview on t.me; for posts the preview does not show, tg.i-c-a.su, then the post's public page; public groups through tg.i-c-a.su |
| `telegram comments` | the post's public page and Telegram's discussion widget on t.me |
| `habr read`, `habr list` | an article's public page on habr.com; Habr's RSS feeds |
| `appstore search`, `appstore read` | Apple's iTunes Search and review feeds |
| `linkedin read` (one public post) | the post's public page |
| `youtube search`, `youtube comments` | your own `yt-dlp`, if installed |

The plugin adds one skill, `hermes-social-reader:social-reader`. Since Hermes 0.21.6 the agent sees it in its
skill index under this full name; on older versions it finds it with `skills_list`. It loads the skill with
`skill_view`. The skill shows the agent the commands. They look like this:

```bash
read.py hn search "hermes agent" --since 2026-11-18 --sort date --brief
read.py x thread https://x.com/<user>/status/<id>
read.py x replies <post-url> --rank likes --limit 30
read.py reddit read https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ --comments 50
read.py reddit list r/<sub> --limit 25 --since 2026-12-01
read.py bluesky read https://bsky.app/profile/<handle>/post/<id> --replies 20
read.py bluesky feed @<handle> --limit 20
read.py telegram read @<channel> --limit 30
read.py telegram read @<group> --limit 50
read.py telegram search <channel> "visa run"
read.py telegram comments https://t.me/<channel>/<post> --limit 50
read.py habr read https://habr.com/ru/articles/<id>/ --limit 10 --replies 2
read.py habr list hub:python --limit 10
read.py appstore read 324715238 --country th --sort helpful --limit 20
read.py linkedin read https://www.linkedin.com/posts/<post-slug>
read.py youtube search "local llm" --limit 5
read.py youtube comments https://www.youtube.com/watch?v=<id> --limit 20 --replies 3 --sort top
read.py reddit search "visa run" --period month --sort new
read.py youtube transcript https://www.youtube.com/watch?v=<id> --lang en
read.py tiktok search "pattaya" --sort likes --limit 10
read.py tiktok list @<name>
read.py tiktok read https://www.tiktok.com/@<name>/video/<id> --comments 20
read.py tiktok transcript https://www.tiktok.com/@<name>/video/<id>
```

Every command prints one JSON object with the source URL of every item. `--brief` shortens items;
`--fields id,url,text` keeps only these fields (`url` is always kept). Exit code `0` means results were found,
`66` nothing was found, `2` a usage or setup error, `1` the source failed. Limits and defaults per source:
[references/channels.md](skills/social-reader/references/channels.md).

The plugin adds no tools, hooks or settings to Hermes: it is one skill and one script. Nothing in it updates
itself.

### Where the reading code comes from

The reading code is [research-sources](https://github.com/SamuelZ12/research-sources) by Samuel Zhang
(MIT), **vendored by allow-list**: 14 files byte-for-byte, one file with three exact replacements, two
small files of our own, all pinned by SHA-256 and checked in CI against the upstream commit. Its account
code (the X cookie session, Chrome and Ego Lite browser control, the PyPI update check) and its Instagram,
TikTok and RedNote readers are not in this repository at all (TikTok here is our own small client of Monid). Details: [VENDORED.md](skills/social-reader/vendor/VENDORED.md).

### Development

```bash
python -m pytest -q                                      # gate, reader, vendor checks, upstream tests
python tools/vendor_rsrc.py --check                      # vendor tree against its manifest
python tools/vendor_rsrc.py --check <research-sources clone>   # ... and against the upstream commit
```

The vendor tree is changed only by `tools/vendor_rsrc.py <local clone>`: it reads the pinned commit from the
clone's git objects, without network, and runs nothing from it. A new upstream commit is taken when a channel
breaks, not on every release.

## Credits and license

MIT, see [LICENSE](LICENSE). The reading code is from
[research-sources](https://github.com/SamuelZ12/research-sources) (MIT, © 2026 Samuel Zhang); two X helpers
come from code ported from @steipete/bird v0.8.0 (MIT, © 2025 Peter
Steinberger). Full texts in [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES). Thanks to
[FxTwitter](https://github.com/FxEmbed/FxEmbed), [Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift)
and [TelegramRSS](https://github.com/xtrime-ru/TelegramRSS) (tg.i-c-a.su) for keeping public data readable.
