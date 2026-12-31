# Channels: limits and what comes back

Read this when a result looks incomplete or a command is refused. Commands start with
`python3 "${HERMES_SKILL_DIR}/scripts/read.py"`.

## hn — Hacker News (Algolia)

- `hn search "<words>"`: `--limit` 1–100 (default 30), `--sort relevance|date`, `--since`/`--until`
  YYYY-MM-DD (UTC; `--until` is exclusive). Items are stories with `engagement.points` and comment counts.
- `hn read <item URL or ID>`: the story (or poll, or comment) first, then comments depth-first in posting
  order, not ranked. `--comments` 0–1000 (default 50). `meta.readable_comments` says how many exist.

## x — X through FxTwitter

- `x read <post> [<post> ...]`: one item per post, in order. When FxTwitter fails for a post, X's embed
  endpoint and then vxtwitter are tried (`item.source` says which answered; vxtwitter carries no article bodies
  or poll results, a note says so). A post that does not exist is not retried elsewhere. Long articles, polls and media links are in
  `text` and `raw`; a text over 8000 characters is cut with a marker, so a very long article is not read whole (`meta.partial`). A post that cannot be read is listed in `meta.failed`; the others still come back.
- `x thread <post>`: the author's own thread around the post. `meta.notes` says when FxTwitter may have
  cut it short (then `meta.partial` is true), and names the post it replies to.
- `x replies <post>`: `--rank likes|recency`, `--limit` (default 100). FxTwitter can stop early; the note
  then gives the count the post shows, and `meta.partial` is true.
- `x read` and `x replies` stop by themselves about 25 s before the time limit of one call (150 s by default) and return
  what they read: `meta.partial` is true, `meta.truncated` is `time_cap`, and a note says what is left. Ask for the
  remaining posts in another call; the replies cannot be continued.
- No search and no timelines in this plugin.
- Pauses: FxTwitter's rate limit (429) pauses every X action. FxTwitter answers other refusals as service
  errors, which pause nothing.

## reddit — threads and subreddit lists from the Arctic Shift archive, with Monid as the second source

- `reddit read <post or comment URL | redd.it link | post ID>`; `--comments` 0–200 (default 50; at most 100 come through Monid), sorted by
  archived score. A comment URL focuses on that comment and its replies.
- The data is an archive snapshot: scores and comments can lag behind live Reddit, and removed or deleted
  text shows as such. `meta.notes` gives the snapshot age. Say it is an archive copy.
- Share links (`/s/...`) are refused: ask for the permanent link (`.../comments/<id>/...`).
- On a very large thread the archive cannot build the comment tree in time. The read then takes the first
  100 comments by time from the archive's comment search and returns the best-scored of them; `meta.notes`
  says so. Comments posted later are missing from such a read: say the comments are a partial sample.
- `reddit list <name | r/name | reddit.com/r/... link>`: the subreddit's latest posts, newest first; `--limit`
  1–100 (default 25), `--since` YYYY-MM-DD (from midnight UTC). The archive's page of 100 newest posts is read
  once; posts it marks as removed or deleted are left out (on busy subreddits most fresh posts are), so a list
  can hold fewer posts than asked, and `meta.notes` says how many were left out and the date of the newest
  post. The archive lags Reddit by about a day: `--since` yesterday can come back empty.
  Only the 100 newest posts are read: with `--since` far back, older posts of the period are missing (a note
  says so). Then, and when that page gave fewer posts than asked, `meta.partial` is true.
- An empty list (exit 66) means the archive has no posts for that period; the subreddit may be private, may
  not exist or may not be archived — the answer does not say which.
- The archive sometimes answers "Timeout" (HTTP 422) when busy: the plugin retries once after 20 s, then says
  to try again in a few minutes (with a Monid key it asks Monid instead of waiting). The retry fits into the time limit of the call: when too little is left, there is none.
- When the archive itself is down, both actions end with `upstream_error` and "the Reddit archive ... is not working now":
  tell the user Reddit cannot be read until the archive is back (or with a Monid key, below). Reddit is not paused; do not
  retry in a loop.
- With the user's Monid key, `reddit read` and `reddit list` go on to Monid when the archive fails, is paused or has nothing.
  What the archive gave is kept: a post it had without comments gets only the comments from Monid. `meta.sources` shows both.
  - `read`: up to 100 comments (4 pages of 25) in thread order, not by score; texts are cut at 1000 characters and end with
    an ellipsis. "Read N comments of M" is in the notes: when fewer came than you asked for and than there are, `meta.partial` is
    true. A comment link is looked for among the comments read; when it is not there, the answer is `not_found`.
  - The post's text can be a machine translation into English, cut without a mark (a note says so each time).
  - A post Monid cannot find while its comments come: the first item has a link and no text, `meta.failed` names the post.
  - `list`: one page of the 25 newest posts; `meta.partial` is true when `--limit` or `--since` reaches past it.
- `reddit search "<words>"` (Monid only): `--limit` 1–25 (default 25), `--sort relevance|new|top|comments`, `--period
  day|week|month|year|all` (default `month`). One request, the current Reddit, texts in their own language.

## bluesky — public posts, without signing in

- `bluesky read <bsky.app/profile/<handle>/post/<id> | at://<handle>/app.bsky.feed.post/<id>>`: the post, then
  its replies (up to 3 levels deep) in Bluesky's order, each followed by its own replies; `raw.depth` and
  `raw.parent_id` give the place of each. `--replies` 0–100 (default 20) cuts on our side; the note says how
  many of how many. A post that answers another names it in `raw.reply_to`; that post is not fetched.
- `bluesky feed <handle | @handle | DID | profile link>`: the author's latest posts and their own threads,
  newest first, the pinned post first (`raw.pinned`); a repost names the reposter in `raw.repost_by`, while
  `author` is who wrote it. `--limit` 1–100 (default 20). Bluesky builds the author's threads page by page and
  can return fewer posts than asked; the reader asks for pages of at least 30 and reads on by the cursor, up to
  3 requests, and says so in `meta.notes` (with `meta.partial`) if the feed was still short.
- Authors can ask not to be shown to people who are not signed in (`!no-unauthenticated`). This plugin reads
  without signing in and keeps to that: such a post and such an author's feed (reposts included) are refused,
  such replies and feed posts are left out and counted in `meta.notes`, a quote of such a post is hidden. In busy threads many replies are left out.
- A missing or blocked post is `not_found` and pauses nothing. Bluesky's rate limit (`rate_limited`) and a
  refusal of the service (`blocked`) pause Bluesky. No search.

## telegram — public channels from their web preview, comments, and public groups

- `telegram read <channel | @channel | t.me/channel | t.me/s/channel>`: the latest posts, newest first, from
  the channel's public web preview; `--limit` 1–100 (default 20) reads older pages as needed (at most 5 pages,
  about 20 posts each, one second apart; `meta.partial` when it stopped at the fifth); `--before <post number>` starts
  below that post.
- `telegram read <t.me/channel/<post> | channel/<post>>`: one post (no `--limit` or `--before`). A link to a message in a
  group's topic (`t.me/group/<topic>/<message>`) works too.
- A page Telegram gives for another channel than the asked one is `url_mismatch`, and nothing from it is shown; the
  message names that channel. It may be the same channel under another name: ask the user, or ask for it by that name.
- `telegram search <channel> "<words>"`: the channel's posts with those words (Telegram's own search of the
  channel), newest first; `--limit` as above.
- Public channels whose owners keep the web preview on, and public groups (below). Private channels and groups
  and invite links (`t.me/+...`, `joinchat`, `t.me/c/...`) are refused; a name that is neither (no such name, a
  user, a bot, a channel with the preview turned off) is `not_found` and pauses nothing.
- Text keeps line breaks and full link addresses. Photos, videos, files and polls are named in the text
  (`[photo]`, `[video]`, `[file: ...]`, the poll's question and shares); media the preview cannot show are
  marked as such; nothing is downloaded. `raw.forwarded`, `raw.reply_to` and `engagement.views` as shown.
- Posts Telegram opens only in its app ("rich messages") are not in the preview. Their text is asked from
  tg.i-c-a.su (TelegramRSS, a third-party service), one request per call covering up to 100 post numbers; for one
  post by its link, only after the channel's web preview answered. A text from it stands under
  `[text from tg.i-c-a.su: ...]` (`[text from tg.i-c-a.su, not complete: ...]` when the service has only part of
  the post), `raw.text_from` is `tg.i-c-a.su`, and `meta.notes` names those posts. It is used only when the
  service's answer is about this channel and this post.
- When the service is off, paused or does not have the post: one post by its link gets the start of the post
  (about 1000 characters) from its link preview, under a `[text from the post's link preview, ...]` line, without
  links and formatting and with hidden text as dots; otherwise, and always in a channel's posts and a search when
  the service did not help, `text` is `[post not shown: Telegram opens it only in its app]` and `meta.notes` lists
  those posts. `meta.partial` is true and `meta.truncated` is `post_text` whenever a text is missing or not
  complete: say what was not read, and never retell the start as the whole post.
- `telegram read <group | @group | t.me/group>`: a public group's latest messages, newest first, through
  tg.i-c-a.su; `--limit` 1–100 (default 20), `--before <message number>`. Telegram has no web preview for groups:
  the name's public page on t.me must show a group (its "N members" line) before the service is asked.
  `backend` is `tg.i-c-a.su`; `raw.kind: message`, `raw.reply_to_id` (the message it answers), `author` the
  person's first name (or the channel or group a message was sent as; null for a deleted account),
  `raw.author_username`; nothing else is added about people (the messages themselves may name others), and a
  forward from a hidden sender is `[forwarded]` without a name. Service messages (joins, pins) and messages whose sender
  forbids copying are left out and counted in a note; a group that forbids copying is `blocked`. A name ending in
  `bot` is never sent to the service (it refuses such names as bots and counts that toward a ban): such a group is
  `not_found`, and a channel of such a name gets no text for its hidden posts. One message of a
  group by its link is read from t.me as a post. `telegram search` does not search groups.
- `telegram comments <t.me/channel/<post> | channel/<post>>`: the post, then its latest comments from Telegram's
  discussion widget, oldest first; `--limit` 1–100 (default 20). Two requests. The widget never shows more than the
  100 latest, so older ones are reached only by their own link: `t.me/channel/<post>?comment=<number>` returns
  up to `--limit` comments around that one.
  - The first item is the post (`engagement.comments`: how many comments there are). A comment's `raw` has
    `kind: comment`, `post_id`, `reply_to_id` (the comment it answers; null for an answer to the post itself) and
    `author_username` when Telegram links the author. Telegram leaves names out at times: `author` is then null. Media are named, not downloaded. A `text` of
    `[comment not shown: ...]` was not read. Of a post Telegram opens only in its app, only `telegram read` gets the start.
  - No comments, or comments turned off: the post alone, and a note says which. A note
    says how many of how many are shown: the rest are over `--limit`, or deleted, or hidden. No such post, or no such comment under it: `not_found`.
  - If the widget fails, the post comes back with the error (`meta.partial`).
- If a later page fails, the posts already read come back with the error (`meta.partial`). Telegram's rate
  limit pauses Telegram. A page without the post list is an error: the preview's layout changed.
- tg.i-c-a.su is paused on its own (`telegram service` in `doctor`), never Telegram as a whole: after a rate limit
  for what it asks and at least 10 minutes, after a ban or another refusal for what it asks plus 25 hours; a server
  error or a timeout pauses nothing. While it is paused, hidden posts are read as without it and a group is
  `rate_limited`. Settings `telegram_service` and `telegram_groups` (both on unless `false`) turn each use off.

## appstore — Apple App Store

- `appstore search "<name>"`: apps with IDs; `--limit` 1–200, `--country` two letters (default `us`).
- `appstore read <ID | apps.apple.com URL | name>`: reviews; `--sort recent|helpful`, `--limit`,
  `--max-requests` 1–20 (default 8). Reviews are per storefront: use the country the user cares about
  (`--country th` for Thailand). A name that matches several apps returns a usage error with candidates.

## linkedin — one public post

- `linkedin read <post URL>` (`/posts/...` or `/feed/update/urn:li:...`). The public page shows only some
  comments; the note says how many of how many. LinkedIn sometimes answers with a login wall
  (`auth_failed`): the plugin then pauses LinkedIn for a while. Profiles are not supported.

## youtube — search, comments and transcripts

- `youtube search "<words>"`: `--limit` 1–20 (default 10). Needs `yt-dlp` on PATH (`read.py doctor` tells).
  Dates are approximate (from "3 weeks ago").
- `youtube comments <video link or ID>`: watch, youtu.be, Shorts, live and embed links, or the 11-character ID.
  `--limit` 1–50 top-level comments (default 20), `--replies` 0–5 replies under each (default 3), `--sort top|new`
  (default `top`, YouTube's order); never more than 100 comments in all, replies included: past that, replies
  stop at the cap and later comments come with fewer (`meta.notes` says so). Needs `yt-dlp` 2025.11.12 or newer.
  - The first item is the video (`raw.kind: video`): title, channel, upload day, views, and the first 500
    characters of its description. Then the comments in YouTube's order (`raw.kind: comment`), each followed by
    its replies (`raw.kind: reply`, `raw.parent_id`, `raw.depth`: a reply to a reply is one level deeper).
  - About each commenter only the @handle YouTube shows (no channel ID, link or picture). `published_at` is a day worked out from "3 years ago"
    (`raw.time_text` keeps YouTube's words); likes are rounded by YouTube ("1.2K"). `raw.pinned`,
    `raw.by_uploader`, `raw.hearted`, `raw.edited` mark what the page marks. YouTube does not say how many
    comments a video has in all.
  - Comments yt-dlp sent in a form the plugin cannot read are counted in a note, and `meta.partial` is true.
  - Turned-off comments, a live event that has not started and a video with no comments are told apart in
    `meta.notes`; the video still comes back.
  - From a server or data centre YouTube may ask to sign in (`blocked`). That pauses `youtube comments` only;
    search goes on. From a home connection it works; this plugin never uses cookies or accounts.
- `youtube transcript <video link or ID>` (Monid only): the video's words as one text, without times; `raw.language` is its
  language. `--lang` asks for a two-letter language; when another one comes, a note says so. Cut at 100 000 characters.
  `not_found` means no subtitles, or Monid did not find them.

## tiktok — through Monid, on the user's own key

- `tiktok search "<words>"`: `--limit` 1–20 (default 20), `--sort relevance|likes|new`, `--period day|week|month|3months|6months`
  (default: any time). Some counts and dates can be null here, and a caption can be cut.
- `tiktok list <name | @name | tiktok.com/@name>`: `--limit` 1–10 (default 10). Pinned videos come first, whatever their date.
- `tiktok read <link>`: the video, then its top-level comments; `--comments` 0–20 (default 20). Replies are only counted.
- `tiktok transcript <link>`: the video's words as one text; its language is not named. Cut at 100 000 characters.
- A link must be the full one, `tiktok.com/@<name>/video/<number>` (or `/photo/`). A short link (`vm.`, `vt.`, `/t/`) or a bare
  number is refused: ask the user to open it and copy the full address.

## Monid — the optional key

- The key is `MONID_API_KEY` in Hermes' `.env`; without it the actions marked "Monid only" end with `config`, and everything
  else works as if Monid did not exist. `read.py doctor` says whether it is set. `"monid": false` in the settings turns Monid
  off. Without a restart of Hermes a new key is not seen.
- Only Monid's free tools are asked, each time with a price limit of 0. Limits are Monid's: 50 requests an hour and 200 a day on
  social sites, for everything on the user's account; an empty answer counts too. A thread takes up to 5 requests, a TikTok
  video 2, the rest 1.
- Monid is paused on its own (`monid` in `doctor`), never with the archive or YouTube: after a used-up limit until it opens
  again, for a day when its answers no longer say what a request cost. If a request cost money, Monid stays off until the user's
  `doctor --reset`: tell the user.

## habr — articles with comments, and feeds (habr.com)

- `habr read <article>`: a habr.com link (`/ru|en/articles|news|posts/<number>/`, a company blog's
  `/ru/companies/<c>/articles/<number>/`, the short `/p/<number>/`, with or without `www.`, a query or an anchor) or the bare number. Other
  Habr sites (Q&A, Career, Freelance) are not read. `--limit` 0–100 comment threads (default 20; 0: the article
  alone), `--replies` 0–10 replies under each (default 3), `--sort top|new` (threads by rating, default, or
  newest first).
  - One request: the article's public page carries the article and all its comments. A company blog's article
    asked by its number or a plain link moves to the company's address: that one move is followed after 10 s
    (habr.com asks 10 s between requests), so such a read takes about 11 s.
  - The first item is the article (`raw.kind: article`): title, the author's nickname, date, link, hubs, tags,
    company, reading time; `engagement`: rating, views, bookmarks, comments. Its text is plain text: headings
    (`##`), lists, quotes (`>`), code as it is, table rows (`a | b`), links as "words (address)", images and
    formulas named (`[image: …]`, `[formula: …]`). The gate cuts the article at 60 000 characters and says how
    long it was.
  - Then the threads (`raw.kind: comment`), each followed by its replies in the thread's order (`raw.kind: reply`,
    `raw.parent_id`, `raw.depth`); a reply to a reply goes one level deeper and counts against its thread's share.
    `meta.notes` says how many comments and threads are shown of all; `meta.readable_comments` is the total.
    A deleted comment stays in its place as `[deleted]` without an author. About people only nicknames.
  - The answer with comments is usually larger than 20 KB and goes to a file; `--limit 0`, a smaller `--limit` or
    `--brief` keep it short. Should the 150 s limit of one run end the read (the move, a slow page), the article is
    lost with it: read again with `--limit 0`.
  - No article (404), an article closed in the reader's country (451) or hidden by Habr (403 with Habr's own
    page) is `not_found` and pauses nothing. A 403 or a page that is not Habr's (an anti-bot check) is `blocked`
    and pauses Habr.
  - Separate reads are not spaced out by the plugin: read one article at a time, not many in a row.
  - On Windows, Python sometimes fails to check habr.com's certificate (`network_error`, "certificate verify
    failed"); trying again usually works.
- `habr list <feed>`: `all`, `hub:<alias>`, `company:<alias>`, `user:<alias>` (the author's articles) or the link
  of such a habr.com page. `--limit` 1–100 (default 20), `--lang ru|en` (default: the link's language, else `ru`).
  Each item: title, link, the author's nickname (`raw.company` when written for a company), date,
  `raw.categories`, and the teaser, at most 300 characters. An empty feed is "nothing found" (exit 66).
- No search: Habr's search is closed to robots. Habr's texts are for personal, non-commercial reading with the
  author's name and the link kept.

## Pauses and files

- `rate_limited`, `blocked` and LinkedIn's `auth_failed` pause that source (6 h by default); `blocked` on
  `youtube comments` pauses that action only. The refusal says
  until when. Do not retry in a loop; tell the user. `read.py doctor --reset` lifts pauses: only when the user
  asks for it.
- A large answer is saved twice (`meta.items_in_file` items): `meta.text_file` is text in lines of at most 1500
  characters, to be read to its end with `read_file`; `meta.output_file` is the same answer as one line of JSON.
- A settings file that cannot be read, or a wrong value of `channels_off`, `telegram_service`, `telegram_groups` or `monid`, is a
  `config` error and nothing is asked: the user may have turned that source off.
- Links are read with or without `https://` (YouTube, LinkedIn and App Store links need it).
