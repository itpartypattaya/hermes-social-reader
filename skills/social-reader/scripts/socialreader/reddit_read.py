"""`reddit read`: one thread by its link, from the Arctic Shift archive. No live Reddit, no browser.

The link patterns and `parse_post` are research-sources' (src/rsrc/channels/reddit.py at 9faa9c4,
Copyright (c) 2026 Samuel Zhang, MIT). A share link (/s/) is refused here without a request: resolving
it needs live Reddit, which this plugin does not open.
"""

import re

from rsrc import envelope as env
from rsrc.channels import reddit_archive

CHANNEL = "reddit"
MAX_COMMENTS = 200

_POST_URL = re.compile(r"^https?://(?:(?:www|old|new|np|m|sh)\.)?reddit\.com/(?:(?:r|u|user)/[^/]+/)?"
                       r"comments/([a-z0-9]+)(?:/[^/?#]+(?:/([a-z0-9]+))?)?(?:/?\.(?:json|rss))?/?(?:[?#].*)?$",
                       re.IGNORECASE | re.ASCII)
_SHORT_URL = re.compile(r"^https?://redd\.it/([a-z0-9]+)/?(?:[?#].*)?$", re.IGNORECASE | re.ASCII)
_SHARE_URL = re.compile(r"^https?://(?:(?:www|old|new|np|m|sh)\.)?reddit\.com(/(?:r|u|user)/[^/]+/s/[A-Za-z0-9]+)",
                        re.IGNORECASE)
_BARE_ID = re.compile(r"^(?:t3_)?([a-z0-9]{4,12})$", re.IGNORECASE | re.ASCII)

SHARE_REFUSAL = ("Reddit share links (/s/...) are not supported: opening one needs live Reddit. "
                 "Ask for the thread's permanent link (reddit.com/r/<sub>/comments/<id>/...) or its post ID.")


def register(subparsers, run=None) -> None:
    parser = subparsers.add_parser("reddit", help="Reddit threads by link, from the Arctic Shift archive")
    actions = parser.add_subparsers(dest="reddit_action", metavar="ACTION", required=True)
    read = actions.add_parser("read", help="one thread: the post and its top comments")
    read.add_argument("post", help="post or comment URL, redd.it link, t3_ID or ID")
    read.add_argument("--comments", type=int, default=50, help=f"comments, 0-{MAX_COMMENTS} (default 50)")
    read.set_defaults(run=run or run_read, action="read")


def parse_post(value: str) -> tuple[str, str | None] | None:
    value = value.strip()
    post = _POST_URL.match(value)
    if post:
        post_id, comment_id = post.groups()
        return post_id.lower(), comment_id.lower() if comment_id else None
    for pattern in (_SHORT_URL, _BARE_ID):
        match = pattern.match(value)
        if match:
            return match.group(1).lower(), None
    return None


def run_read(args, ctx) -> dict:
    input_ = {"post": args.post, "sort": "top", "comments": args.comments}
    if not 0 <= args.comments <= MAX_COMMENTS:
        return env.usage(CHANNEL, "read", f"--comments must be between 0 and {MAX_COMMENTS}, got {args.comments}")
    if _SHARE_URL.match(args.post.strip()):
        return env.usage(CHANNEL, "read", SHARE_REFUSAL)
    target = parse_post(args.post)
    if target is None:
        return env.usage(CHANNEL, "read", f"not a Reddit post URL or ID: {args.post.strip()!r}")
    post_id, comment_id = target
    if comment_id:
        input_["comment_id"] = comment_id
    return reddit_archive.read(ctx, input_, post_id)
