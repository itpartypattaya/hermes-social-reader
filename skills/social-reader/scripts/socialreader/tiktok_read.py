"""TikTok through Monid, on the user's own key: search, an account's latest videos, one video with its top comments, and
the words spoken in it. Without a key there is no TikTok here: TikTok answers servers with a check, not with data.

A video is named by its full link. A bare number says nothing about the site it is from, and a short link has to be
opened to know the video; both are refused without a request.
"""

import re

from rsrc import envelope as env

from socialreader import monid

CHANNEL = "tiktok"
MAX_QUERY = 200
MAX_SEARCH, MAX_LIST, MAX_COMMENTS = 20, 10, 20
SORTS = {"relevance": "relevance", "likes": "most-liked", "new": "date-posted"}
PERIODS = {"day": "yesterday", "week": "this-week", "month": "this-month", "3months": "last-3-months",
           "6months": "last-6-months"}
SOURCE = "Read from TikTok through Monid (monid.ai)."

_VIDEO = re.compile(r"^(?:https?://)?(?:(?:www|m)\.)?tiktok\.com/@([A-Za-z0-9_.]{1,64})/(video|photo)/(\d{8,25})/?(?:[?#].*)?$",
                    re.IGNORECASE | re.ASCII)
_PROFILE = re.compile(r"^(?:https?://)?(?:(?:www|m)\.)?tiktok\.com/@([A-Za-z0-9_.]{1,64})/?(?:[?#].*)?$",
                      re.IGNORECASE | re.ASCII)
_HANDLE = re.compile(r"^@?([A-Za-z0-9_.]{1,64})$", re.ASCII)
NOT_A_VIDEO = ("not a full TikTok video link: {!r}; give it as tiktok.com/@<author>/video/<number>. A short link "
               "(vm.tiktok.com, vt.tiktok.com, tiktok.com/t/...) must be opened first: ask the user for the full one")


def register(subparsers) -> None:
    parser = subparsers.add_parser("tiktok", help="TikTok videos, comments and transcripts, on the user's own Monid key")
    actions = parser.add_subparsers(dest="tiktok_action", metavar="ACTION", required=True)
    search = actions.add_parser("search", help="videos by words")
    search.add_argument("query")
    search.add_argument("--sort", choices=tuple(SORTS), default="relevance")
    search.add_argument("--period", choices=tuple(PERIODS), help="only videos of this period (default: any time)")
    search.add_argument("--limit", type=int, default=MAX_SEARCH, help=f"videos, 1-{MAX_SEARCH} (default {MAX_SEARCH})")
    search.set_defaults(run=run_search, action="search")
    listing = actions.add_parser("list", help="an account's latest videos")
    listing.add_argument("author", help="nasa, @nasa or a tiktok.com/@nasa link")
    listing.add_argument("--limit", type=int, default=MAX_LIST, help=f"videos, 1-{MAX_LIST} (default {MAX_LIST})")
    listing.set_defaults(run=run_list, action="list")
    read = actions.add_parser("read", help="one video and its top-level comments")
    read.add_argument("video", help="a full link to the video")
    read.add_argument("--comments", type=int, default=MAX_COMMENTS,
                      help=f"comments, 0-{MAX_COMMENTS} (default {MAX_COMMENTS})")
    read.set_defaults(run=run_read, action="read")
    transcript = actions.add_parser("transcript", help="the words spoken in one video")
    transcript.add_argument("video", help="a full link to the video")
    transcript.set_defaults(run=run_transcript, action="transcript")


def parse_video(value: str) -> tuple[str, str] | None:
    """(the video's number, its plain link) from a full TikTok link; None for anything else."""
    match = _VIDEO.match(value.strip())
    if not match:
        return None
    author, kind, number = match.groups()
    return number, f"https://www.tiktok.com/@{author}/{kind.lower()}/{number}"


def parse_author(value: str) -> str | None:
    match = _PROFILE.match(value.strip()) or _HANDLE.match(value.strip())
    return match.group(1) if match else None


def _item(row):
    """One video; None when the row does not name one TikTok video in both its id and its link."""
    found = parse_video(row["url"]) if isinstance(row, dict) and isinstance(row.get("url"), str) else None
    if found is None or found[0] != row.get("id"):
        return None
    author = row.get("author") if isinstance(row.get("author"), dict) else {}
    tags = row.get("hashtags") if isinstance(row.get("hashtags"), list) else []
    return env.item(id=found[0], url=found[1], author=monid.text_of(author.get("handle")), source=CHANNEL,
                    published_at=monid.text_of(row.get("postedAt")), text=monid.text_of(row.get("text")),
                    engagement={name: monid.count_of(row.get(name)) for name in ("likes", "comments", "shares", "views")},
                    raw={"kind": "photo" if "/photo/" in found[1] else "video",
                         "author_name": monid.text_of(author.get("displayName")),
                         "duration_seconds": monid.count_of(row.get("durationSeconds")),
                         "hashtags": [tag for tag in tags if isinstance(tag, str)]})


def _videos(output, notes, author=None) -> list:
    """The usable videos of a page (with `author`, only that account's), without repeats."""
    rows = monid.rows(output, "videos")
    items = {}
    for row in rows:
        item = _item(row)
        if item and (author is None or parse_author(item["url"].split("/")[3]).lower() == author.lower()):
            items.setdefault(item["id"], item)
    if rows and not items:
        raise monid.mismatch("videos without a usable id and link, or of another account")
    if len(items) < len(rows):
        notes.append(f"Skipped {len(rows) - len(items)} records that were repeated, unreadable or of another account.")
    return list(items.values())


def _answer(action, input_, session, items=(), notes=(), *, failure=None, failed=(), truncated=None) -> dict:
    return env.envelope(CHANNEL, action, input_, monid.BACKEND, items,
                        error=env.error(failure.code, failure.message) if failure else None,
                        meta={"attempts": session.attempts, "notes": [SOURCE, *notes], "failed": list(failed),
                              "truncated": truncated})


def run_search(args, ctx) -> dict:
    query = args.query.strip()
    if not 1 <= len(query) <= MAX_QUERY:
        return env.usage(CHANNEL, "search", f"the search text must have 1-{MAX_QUERY} characters, got {len(query)}")
    if not 1 <= args.limit <= MAX_SEARCH:
        return env.usage(CHANNEL, "search", f"--limit must be between 1 and {MAX_SEARCH}, got {args.limit}")
    session, notes = monid.Session(ctx), []
    input_ = {"query": query, "sort": args.sort, "period": args.period, "limit": args.limit}
    body = {"query": query, "sortBy": SORTS[args.sort], "limit": args.limit}
    if args.period:
        body["postedWithin"] = PERIODS[args.period]

    def check(output):
        monid.same_words(output, query)
        return _videos(output, notes)
    try:
        items = session.run("/free/tiktok/search", body, check, empty_ok=True) or []
    except monid.Failed as failure:
        return _answer("search", input_, session, failure=failure)
    if items:
        notes.append("Some counts and dates can be missing here, and a caption can be cut; `tiktok read` has them.")
    return _answer("search", input_, session, items[:args.limit], notes)


def run_list(args, ctx) -> dict:
    author = parse_author(args.author)
    if author is None:
        return env.usage(CHANNEL, "list", f"not a TikTok account: {args.author.strip()!r}; give nasa, @nasa or a "
                         "tiktok.com/@nasa link")
    if not 1 <= args.limit <= MAX_LIST:
        return env.usage(CHANNEL, "list", f"--limit must be between 1 and {MAX_LIST}, got {args.limit}")
    session, notes = monid.Session(ctx), []
    input_ = {"author": author, "limit": args.limit}

    def check(output):
        if str(output.get("handle")).lower() != author.lower():
            raise monid.mismatch("another account's videos")
        return _videos(output, notes, author)
    try:
        items = session.run("/free/tiktok/videos", {"handle": author, "limit": args.limit}, check)
    except monid.Failed as failure:
        return _answer("list", input_, session, failure=failure)
    if items:
        notes.append("Pinned videos come first, whatever their date: look at published_at.")
    return _answer("list", input_, session, items[:args.limit], notes)


def run_read(args, ctx) -> dict:
    target = parse_video(args.video)
    if target is None:
        return env.usage(CHANNEL, "read", NOT_A_VIDEO.format(args.video.strip()))
    if not 0 <= args.comments <= MAX_COMMENTS:
        return env.usage(CHANNEL, "read", f"--comments must be between 0 and {MAX_COMMENTS}, got {args.comments}")
    number, url = target
    session, notes = monid.Session(ctx), []
    input_ = {"video": url, "comments": args.comments}

    def check_video(output):
        item = _item(output)
        if item is None or item["id"] != number:
            raise monid.mismatch("another video")
        return item

    def check_comments(output):
        if output.get("videoId") != number:
            raise monid.mismatch("another video's comments")
        return monid.rows(output, "comments")
    try:
        video = session.run("/free/tiktok/video", {"video": url}, check_video)
    except monid.Failed as failure:
        return _answer("read", input_, session, failure=failure)
    total = video["engagement"]["comments"]
    if not args.comments or total == 0:
        notes.append("Comments were not requested." if not args.comments else "The video has no comments.")
        return _answer("read", input_, session, [video], notes)
    try:
        rows = session.run("/free/tiktok/comments", {"video": url, "limit": args.comments}, check_comments)
    except monid.Failed as failure:
        notes.append("The comments did not come: Monid found none, though the video may have them." if failure.missing
                     else "The comments did not come.")
        failed = [{"input": "comments", "code": failure.code, "message": failure.message}]
        return _answer("read", input_, session, [video], notes, failed=failed)
    comments = {}
    for row in rows:
        item = _comment(row, number, url)
        if item:
            comments.setdefault(item["id"], item)
    selected = list(comments.values())[:args.comments]
    replies = sum(item["engagement"]["replies"] or 0 for item in selected)
    notes.append(f"Read {len(selected)} top-level comments; the video has "
                 f"{total if total is not None else 'an unknown number of'} comments, replies included. Replies are not read.")
    if len(comments) < len(rows):
        notes.append(f"Skipped {len(rows) - len(comments)} comment(s) that were repeated or had no text.")
    short = len(selected) < args.comments and (total is None or len(selected) + replies < total)
    return _answer("read", input_, session, [video, *selected], notes, truncated="comments" if short else None)


def _comment(row, number, url):
    if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].isdecimal() \
            or not monid.text_of(row.get("text")):
        return None
    return env.item(id=row["id"], url=url, author=monid.text_of(row.get("author")), text=row["text"], source=CHANNEL,
                    published_at=monid.text_of(row.get("postedAt")),
                    engagement={name: monid.count_of(row.get(name)) for name in ("likes", "replies")},
                    raw={"kind": "comment", "post_id": number})


def run_transcript(args, ctx) -> dict:
    target = parse_video(args.video)
    if target is None:
        return env.usage(CHANNEL, "transcript", NOT_A_VIDEO.format(args.video.strip()))
    number, url = target
    session = monid.Session(ctx)

    def check(output):
        if output.get("videoId") != number:
            raise monid.mismatch("another video's transcript")
        if not monid.text_of(output.get("text")):
            raise monid.mismatch("an empty transcript")
        return env.item(id=number, url=url, text=output["text"], source=CHANNEL, raw={"kind": "transcript"})
    try:
        item = session.run("/free/tiktok/transcript", {"video": url}, check)
    except monid.Failed as failure:
        if failure.missing:
            failure.message = monid.NO_TRANSCRIPT
        return _answer("transcript", {"video": url}, session, failure=failure)
    return _answer("transcript", {"video": url}, session, [item],
                   ["The words are recognised from the video's sound or taken from its captions; Monid does not say in which "
                    "language they are."])
