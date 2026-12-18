"""What fx.py needs from modules this plugin does not ship. Written for hermes-social-reader.

`check_status` and `expand_links` are copied from research-sources' x/search.py at 9faa9c4
(Copyright (c) 2026 Samuel Zhang, MIT), where they sit among code ported from @steipete/bird v0.8.0
(Copyright (c) 2025 Peter Steinberger, MIT); see THIRD_PARTY_NOTICES. Only the 401/403 message of
check_status differs: fx.py calls it for HTTP 429 alone, and the upstream text there is about cookies.
"""

import re

from rsrc.http import AuthError, Blocked, HttpError, RateLimited

VERSION = "1.3.0"  # plugin.json "version"; a test keeps them equal
USER_AGENT = f"hermes-social-reader/{VERSION} (+github.com/itpartypattaya/hermes-social-reader)"

SHORT_LINK = re.compile(r"https?://t\.co/[A-Za-z0-9_-]+")
MEDIA_PERMALINK = re.compile(r"https?://(?:www\.)?(?:x|twitter)\.com/(?:[^/]+|i/web)/status/"
                             r"(\d+)/(?:photo|video)/\d+")


def expand_links(text, urls, media=(), post_id=None):
    """Use only mappings X supplied. A media permalink can belong to a different post."""
    if not text or "t.co/" not in text:
        return text
    replacements = {}
    for entity in urls:
        target = entity.get("expanded_url")
        if isinstance(target, str) and target.startswith(("https://", "http://")):
            replacements[entity.get("url")] = target
    for entity in media:
        target = entity.get("expanded_url")
        if isinstance(target, str) and target.startswith(("https://", "http://")):
            attachment = MEDIA_PERMALINK.fullmatch(target)
            replacements[entity.get("url")] = "" if attachment and attachment[1] == post_id else target
    expanded = SHORT_LINK.sub(lambda m: replacements.get(m[0], m[0]), text)
    if any(link and not target and text.rstrip().endswith(link) for link, target in replacements.items()):
        return expanded.rstrip()
    return expanded


def check_status(status: int, body: bytes) -> None:
    if 200 <= status < 300:
        return
    if status == 401:
        raise AuthError(f"HTTP {status}: the service asked for authentication")
    if status == 403:
        raise Blocked(f"HTTP {status}: the service refused access")
    if status == 429:
        raise RateLimited("HTTP 429: rate limited; stop and retry later")
    excerpt = body[:200].decode("utf-8", "replace")
    raise HttpError(f"HTTP {status}: {excerpt}" if excerpt else f"HTTP {status}")
