"""`youtube comments`: one video's open comments, read by the user's own yt-dlp. No key, no cookies, no account.
`youtube search` is the vendored one with its error messages worded here.

One yt-dlp run per call. All YouTube extractor arguments go in ONE `--extractor-args` value: a second
`youtube:` value replaces the first, comment caps included, and yt-dlp would then read every comment.
`--ignore-no-formats-error` keeps the comments readable where YouTube refuses only the player request (servers,
upcoming live events, age-restricted videos); the same flag turns a missing video into a placeholder, which is
caught here. `skip=hls,dash` leaves out the stream manifests, so every request goes to www.youtube.com.

Errors are worded here, not by the vendored `classify`: its messages carry stderr, where YouTube's refusal
advises passing cookies, and this plugin never uses them.
"""

import json
import re
import time
from dataclasses import replace

from rsrc import envelope as env
from rsrc import proc
from rsrc.channels import youtube
from rsrc.channels.youtube import (_AGE_CHECK, _BLOCK, _GONE, _RATE_LIMIT, _URL, FIXED, META_LIMIT, WATCH,
                                   _day, _YtDlp, parse_video)

CHANNEL = "youtube"
BACKEND = "yt-dlp"
TIMEOUT = 90
MAX_LIMIT, DEFAULT_LIMIT = 50, 20
MAX_REPLIES, DEFAULT_REPLIES = 5, 3
MAX_TOTAL = 100
DESCRIPTION_CHARS = 500
MIN_YTDLP = "2025.11.12"  # the first release whose option parser knows --no-js-runtimes (checked 19.12.2026)
ERROR_TAIL = 200
_COMMENT_ID = re.compile(r"[A-Za-z0-9_.-]+")
RATE_LIMITED = "YouTube rate limit (HTTP 429); stopped without retrying"
BLOCKED = ("YouTube asks to sign in from this IP address (usual for servers and data centres); from a home "
           "connection it works. This plugin reads without signing in.")
DATES = "Comment dates are approximate: YouTube only shows how long ago (\"7 years ago\")."
NO_TOTAL = "YouTube does not say in this answer how many comments the video has in all."


def register(actions) -> None:
    """Adds `comments` to the `youtube` actions."""
    p = actions.add_parser("comments", help="one video's open comments (no key, no cookies)")
    p.add_argument("video", metavar="URL_OR_ID")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                   help=f"top-level comments, 1-{MAX_LIMIT} (default {DEFAULT_LIMIT})")
    p.add_argument("--replies", type=int, default=DEFAULT_REPLIES,
                   help=f"replies under each, 0-{MAX_REPLIES} (default {DEFAULT_REPLIES})")
    p.add_argument("--sort", choices=("top", "new"), default="top", help="YouTube's order (default top)")
    p.set_defaults(run=run_comments, action="comments")


class _Failed(Exception):
    def __init__(self, code, message, rejected=None):
        super().__init__(message)
        self.code, self.message, self.rejected = code, message, rejected or []


def run_comments(args, ctx) -> dict:
    input_ = {"video": args.video, "limit": args.limit, "replies": args.replies, "sort": args.sort}
    if not 1 <= args.limit <= MAX_LIMIT:
        return env.usage(CHANNEL, "comments", f"--limit must be between 1 and {MAX_LIMIT}, got {args.limit}")
    if not 0 <= args.replies <= MAX_REPLIES:
        return env.usage(CHANNEL, "comments", f"--replies must be between 0 and {MAX_REPLIES}, got {args.replies}")
    video_id = parse_video(args.video)
    if video_id is None:
        return env.usage(CHANNEL, "comments",
                         f"expected a YouTube video link or an 11-character video ID, got {args.video.strip()!r}")
    ytdlp = _YtDlp(ctx)
    started = time.monotonic()
    notes = []
    try:
        result = _run(ytdlp, video_id, args.limit, args.replies, args.sort)
        info = _info(result, video_id)
        items, truncated = _items(info, video_id, args.limit, args.replies, result.stderr, notes)
    except _Failed as failure:
        return env.envelope(CHANNEL, "comments", input_, BACKEND, error=env.error(failure.code, failure.message),
                            meta={"attempts": [env.attempt(BACKEND, failure.code, ytdlp.runs, env.elapsed_ms(started))],
                                  "rejected": failure.rejected, "notes": notes})
    return env.envelope(CHANNEL, "comments", input_, BACKEND, items, meta={
        "attempts": [env.attempt(BACKEND, "ok", ytdlp.runs, env.elapsed_ms(started))], "notes": notes,
        "truncated": truncated})


def run_search(args, ctx) -> dict:
    """The vendored search; the message of a failed yt-dlp run is worded here, its code stays."""
    failed = []

    def runner(*call, **options):
        result = (ctx.runner or proc.run)(*call, **options)
        if result.code != 0:
            failed.append(result)
        return result
    answer = youtube.run_search(args, replace(ctx, runner=runner))
    if failed and answer["error"]:
        answer["error"]["message"] = ({"rate_limited": RATE_LIMITED, "blocked": BLOCKED}.get(answer["error"]["code"])
                                      or _exited(failed[-1]))
    return answer


def _run(ytdlp, video_id, limit, replies, sort) -> proc.Result:
    total = min(MAX_TOTAL, limit * (1 + replies))
    extractor = f"youtube:max_comments={total},{limit},{total - limit},{replies};comment_sort={sort};skip=hls,dash"
    argv = ["yt-dlp", *FIXED, "--skip-download", "--write-comments", "--no-js-runtimes", "--no-playlist",
            "--no-cache-dir", "--ignore-no-formats-error", "--extractor-args", extractor, "-j", "--", WATCH + video_id]
    ytdlp.runs += 1
    try:
        result = ytdlp.runner(argv, TIMEOUT, env=ytdlp.environ, stdout_limit=META_LIMIT)
    except proc.Missing:
        raise _Failed("config", "yt-dlp not found on PATH") from None
    except proc.Timeout:
        raise _Failed("timeout", f"yt-dlp did not finish within {TIMEOUT} s") from None
    except proc.Overflow:
        raise _Failed("upstream_error", f"yt-dlp printed more than {META_LIMIT >> 20} MiB; stopped reading") from None
    if result.code != 0:
        raise _Failed(*_classify(result))
    return result


def _has(text, phrases) -> bool:
    low = text.lower()
    return any(phrase in low for phrase in phrases)


def _judge(text) -> tuple[str, str] | None:
    """What YouTube's words in `text` mean, or None. The age check comes before the block phrases, which share
    "sign in to confirm"."""
    if _has(text, _RATE_LIMIT):
        return "rate_limited", RATE_LIMITED
    if _has(text, _AGE_CHECK):
        return "upstream_error", "age-restricted video: YouTube asks to sign in"
    if _has(text, _GONE):
        return "not_found", "YouTube has no such video to show (removed, private or never published)"
    if _has(text, _BLOCK):
        return "blocked", BLOCKED
    return None


def _classify(result) -> tuple[str, str]:
    """Code and message for a run that exited non-zero, read from its ERROR lines: on a server every run also
    warns that the player asked to sign in, which says nothing about why this run failed."""
    err = result.stderr
    if "no such option" in err.lower() and "--no-js-runtimes" in err:
        return "config", f"this yt-dlp is too old to read comments: update yt-dlp to {MIN_YTDLP} or newer"
    judged = _judge(_errors(err))
    return judged or ("upstream_error", _exited(result))


def _errors(stderr) -> str:
    """yt-dlp's ERROR lines, or all it printed when there is none."""
    return "\n".join(line for line in stderr.splitlines() if line.startswith("ERROR:")) or stderr


def _exited(result) -> str:
    message, tail = f"yt-dlp exited with code {result.code}", _tail(_errors(result.stderr))
    return f"{message}: {tail}" if tail else message


def _tail(stderr) -> str:
    """The last line of `stderr` without addresses, its end only; nothing when it gives advice about cookies."""
    lines = [line for line in stderr.splitlines() if line.strip()]
    last = _URL.sub("<url>", lines[-1] if lines else "").strip()
    return "" if "cookie" in last.lower() else last[-ERROR_TAIL:]


def _warnings(stderr) -> list[str]:
    return [line[len("WARNING:"):].strip() for line in stderr.splitlines() if line.startswith("WARNING:")]


def _info(result, video_id) -> dict:
    """The video's JSON object from a run that exited 0, checked to be the video asked for and not a placeholder."""
    try:
        info = json.loads(result.stdout)
    except (ValueError, RecursionError):  # RecursionError: nesting too deep for the JSON parser
        info = None
    if not isinstance(info, dict):
        raise _Failed("upstream_error", "yt-dlp printed something that is not one JSON object")
    returned = info.get("id")
    if returned != video_id:
        if isinstance(returned, str) and parse_video(returned) == returned:
            raise _Failed("url_mismatch", f"asked for video {video_id}, yt-dlp returned {returned}",
                          rejected=[{"url": WATCH + returned, "reason": "url_mismatch"}])
        raise _Failed("url_mismatch", f"asked for video {video_id}, yt-dlp returned an answer without a video ID")
    if not isinstance(info.get("channel"), str) or not info["channel"]:
        # A placeholder, not a video page: with --ignore-no-formats-error a missing, refused or age-restricted video
        # still exits 0. Its warnings say which.
        raise _Failed(*(_judge("\n".join(_warnings(result.stderr)))
                        or ("upstream_error", "YouTube returned no details for this video; try again later")))
    return info


def _items(info, video_id, limit, replies, stderr, notes) -> tuple[list[dict], str | None]:
    """The video, then its comments in YouTube's order; and what makes the answer partial (None: nothing)."""
    items = [_video(info, video_id, notes)]
    truncated = None
    raw = info.get("comments", ...)
    if raw is None:
        notes.append("The live event has not started: YouTube shows no comments yet."
                     if info.get("live_status") == "is_upcoming" else "Comments are turned off for this video.")
    elif not isinstance(raw, list):
        notes.append("YouTube did not return the comments this time; try again later.")
        truncated = "comments_missing"
    elif not raw:
        notes.append("This video has no comments.")
    else:
        comments, skipped, repeats = _comments(raw, video_id, limit, replies)
        items += comments
        roots = sum(1 for c in comments if c["raw"]["kind"] == "comment")
        notes += [f"Showing {roots} comments and {len(comments) - roots} replies, in YouTube's order: each "
                  "comment is followed by its replies (raw.parent_id).", DATES, NO_TOTAL]
        if skipped:
            notes.append(f"Skipped {skipped} unreadable comments (a repeat, a reply without its comment, or no text).")
        if skipped > repeats:  # a repeat is in the answer already, the others are missing from it
            truncated = "comments_unreadable"
        if limit * (1 + replies) > MAX_TOTAL:
            notes.append(f"At most {MAX_TOTAL} comments in all, replies included: replies are shown only until that "
                         "cap, so later comments may come with fewer replies than asked.")
    warned = [" ".join(_URL.sub("<url>", w).split()) for w in _warnings(stderr)]
    about = [w for w in warned if "comment" in w.lower() and "comments are turned off" not in w.lower()]
    if about:
        notes.append("yt-dlp warned about the comments (details left out)." if "cookie" in about[0].lower()
                     else "yt-dlp warned about the comments: " + about[0][:ERROR_TAIL])
        truncated = truncated or "comments_warning"
    return items, truncated


def _video(info, video_id, notes) -> dict:
    description = info.get("description") if isinstance(info.get("description"), str) else ""
    if len(description) > DESCRIPTION_CHARS:
        notes.append(f"The video's description is cut to its first {DESCRIPTION_CHARS} characters.")
    views = info.get("view_count")
    return env.item(id=video_id, url=WATCH + video_id, title=_text(info.get("title")), author=info["channel"],
                    published_at=_day(info.get("upload_date")) or _from_timestamp(info.get("timestamp")),
                    text=description[:DESCRIPTION_CHARS] or None,
                    source=CHANNEL, engagement={"views": views} if _count(views) else None, raw={"kind": "video"})


def _comments(raw, video_id, limit, replies) -> tuple[list[dict], int, int]:
    """(items, entries skipped, how many of those were repeats). Up to `limit` comments, each with up to `replies` replies in its thread. YouTube threads replies: a reply
    can answer a reply (its `parent` is that reply), so a reply goes one level below whatever it answers and counts
    against its comment's share."""
    items, placed, under, roots, skipped, repeats = [], {}, {}, 0, 0, 0  # placed: id -> (its comment's id, depth)
    for entry in raw:
        cid = entry.get("id") if isinstance(entry, dict) else None
        text = entry.get("text") if isinstance(entry, dict) else None
        if not isinstance(cid, str) or not cid or not isinstance(text, str) or not text or cid in placed:
            skipped += 1
            repeats += isinstance(cid, str) and cid in placed
            continue
        parent = entry.get("parent")
        if parent == "root":
            if roots == limit or len(items) == MAX_TOTAL:
                placed[cid] = (None, 0)  # left out by the cap, not unreadable: its replies go with it
                continue
            roots += 1
            placed[cid] = (cid, 1)
        elif isinstance(parent, str) and placed.get(parent, (None, 0))[0] is not None:
            root, depth = placed[parent]
            if under.get(root, 0) == replies or len(items) == MAX_TOTAL:
                placed[cid] = (None, 0)
                continue
            under[root] = under.get(root, 0) + 1
            placed[cid] = (root, depth + 1)
        elif isinstance(parent, str) and parent in placed:  # under a comment the cap left out
            placed[cid] = (None, 0)
            continue
        else:  # a reply whose comment is not in the answer at all
            skipped += 1
            continue
        items.append(_comment(entry, cid, text, video_id, placed[cid][1]))
    return items, skipped, repeats


def _comment(entry, cid, text, video_id, depth) -> dict:
    reply = depth > 1
    time_text = _text(entry.get("_time_text"))
    likes = entry.get("like_count")
    return env.item(
        id=cid, url=f"{WATCH}{video_id}&lc={cid}" if _COMMENT_ID.fullmatch(cid) else None,
        author=_text(entry.get("author")), published_at=_from_timestamp(entry.get("timestamp")), text=text,
        source=CHANNEL, engagement={"likes": likes} if _count(likes) else None,
        raw={"kind": "reply" if reply else "comment", "parent_id": entry["parent"] if reply else None,
             "depth": depth, "time_text": time_text, "pinned": entry.get("is_pinned") is True,
             "by_uploader": entry.get("author_is_uploader") is True, "hearted": entry.get("is_favorited") is True,
             "edited": time_text is not None and "(edited)" in time_text})


def _text(value):
    return value if isinstance(value, str) and value else None


def _count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _from_timestamp(value):
    """The day only: yt-dlp derives the time from "N years ago"."""
    if not _count(value):
        return None
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(value))
    except (OverflowError, OSError, ValueError):  # a number no calendar holds
        return None
