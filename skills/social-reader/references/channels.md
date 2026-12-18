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
  `text` and `raw`; a text over 8000 characters is cut with a marker, so a very long article is not read whole. A post that cannot be read is listed in `meta.failed`; the others still come back.
- `x thread <post>`: the author's own thread around the post. `meta.notes` says when FxTwitter may have
  cut it short, and names the post it replies to.
- `x replies <post>`: `--rank likes|recency`, `--limit` (default 100). FxTwitter can stop early; the note
  then gives the count the post shows.
- No search and no timelines in this plugin.
- Pauses: FxTwitter's rate limit (429) pauses every X action. FxTwitter answers other refusals as service
  errors, which pause nothing.

## reddit — one thread from the Arctic Shift archive

- `reddit read <post or comment URL | redd.it link | post ID>`; `--comments` 0–200 (default 50), sorted by
  archived score. A comment URL focuses on that comment and its replies.
- The data is an archive snapshot: scores and comments can lag behind live Reddit, and removed or deleted
  text shows as such. `meta.notes` gives the snapshot age. Say it is an archive copy.
- Share links (`/s/...`) are refused: ask for the permanent link (`.../comments/<id>/...`).
- On a very large thread the archive cannot build the comment tree in time. The read then takes the first
  100 comments by time from the archive's comment search and returns the best-scored of them; `meta.notes`
  says so. Comments posted later are missing from such a read: say the comments are a partial sample.

## appstore — Apple App Store

- `appstore search "<name>"`: apps with IDs; `--limit` 1–200, `--country` two letters (default `us`).
- `appstore read <ID | apps.apple.com URL | name>`: reviews; `--sort recent|helpful`, `--limit`,
  `--max-requests` 1–20 (default 8). Reviews are per storefront: use the country the user cares about
  (`--country th` for Thailand). A name that matches several apps returns a usage error with candidates.

## linkedin — one public post

- `linkedin read <post URL>` (`/posts/...` or `/feed/update/urn:li:...`). The public page shows only some
  comments; the note says how many of how many. LinkedIn sometimes answers with a login wall
  (`auth_failed`): the plugin then pauses LinkedIn for a while. Profiles are not supported.

## youtube — search only

- `youtube search "<words>"`: `--limit` 1–20 (default 10). Needs `yt-dlp` on PATH (`read.py doctor` tells).
  Dates are approximate (from "3 weeks ago"). No video details or transcripts in this plugin.

## Pauses and files

- `rate_limited`, `blocked` and LinkedIn's `auth_failed` pause that source (6 h by default). The refusal says
  until when. Do not retry in a loop; tell the user. `read.py doctor --reset` lifts pauses: only when the user
  asks for it.
- A large answer is saved to `meta.output_file` (`meta.items_in_file` items); read it with `read_file`.
