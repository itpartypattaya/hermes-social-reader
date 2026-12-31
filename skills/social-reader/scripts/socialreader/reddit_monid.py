"""Reddit through Monid: `reddit search`, and the second source of `reddit read` and `reddit list` when the Arctic
Shift archive fails or has nothing.

Items have the archive's shape: Monid's rows are given to the archive's own item builder under its field names.
What Monid does differently is said in the notes: comments come in thread order, not by score; texts are cut at 1000
characters; a post read by its link can arrive machine-translated, and then cut without a mark.
"""

import calendar
import datetime as dt
import math

from rsrc import envelope as env
from rsrc import http
from rsrc.channels import reddit_archive

from socialreader import monid

CHANNEL = "reddit"
PAGE = 25  # the most Monid gives in one call, posts or comments
MAX_PAGES = 4  # comment pages of one read: a thread costs at most five calls of the user's fifty an hour
SORTS = ("relevance", "new", "top", "comments")
PERIODS = {"day": "yesterday", "week": "this-week", "month": "this-month", "year": "this-year", "all": "all-time"}

SOURCE = "Read from Reddit through Monid (monid.ai)."
TRANSLATED = ("The post's title and text come from Monid's post reader: they can be a machine translation into English, cut "
              "without a mark. Do not quote them as the author's words.")
ORDER = "Comments are in thread order, not by score."


def _epoch(value):
    """Seconds since 1970 of an ISO time such as 2026-12-31T14:38:54.000Z, or None."""
    try:
        return calendar.timegm(dt.datetime.fromisoformat(value).utctimetuple())
    except (TypeError, ValueError, OverflowError):
        return None


def _is_id(value) -> bool:
    return isinstance(value, str) and reddit_archive.ID.fullmatch(value) is not None


def _post_item(row):
    """One Monid post as an archive item; None when the row has no usable id, subreddit or content."""
    sub = row.get("subreddit") if isinstance(row, dict) else None
    if not isinstance(sub, str) or not reddit_archive.SUBREDDIT.fullmatch(sub) or not _is_id(row.get("id")):
        return None
    author = row.get("author")
    archive_row = {"id": row["id"], "subreddit": sub, "title": row.get("title"), "selftext": row.get("text"),
                   "author": author.get("handle") if isinstance(author, dict) else None,
                   "created_utc": _epoch(row.get("postedAt")), "score": row.get("likes"),
                   "num_comments": row.get("comments"), "upvote_ratio": row.get("upvoteRatio")}
    try:
        return reddit_archive._item(archive_row, "t3_" + row["id"], f"/r/{sub}/comments/{row['id']}/", {})[0]
    except http.HttpError:  # neither a title nor a text
        return None


def _comment_item(row, post_id, path):
    if not isinstance(row, dict) or not _is_id(row.get("id")):
        return None
    parent, depth = row.get("parentId"), row.get("depth")
    if parent is not None and not _is_id(parent):
        return None
    archive_row = {"id": row["id"], "body": row.get("text"), "author": row.get("author"),
                   "created_utc": _epoch(row.get("postedAt")), "score": row.get("likes"),
                   "parent_id": "t1_" + parent if parent else "t3_" + post_id}
    try:
        return reddit_archive._item(archive_row, "t3_" + post_id, path, {},
                                    depth=depth if type(depth) is int and depth >= 0 else -1)[0]
    except http.HttpError:  # no text
        return None


def _posts(rows, notes, *, subreddit=None):
    """The usable posts of a page, without repeats; Failed when the page has rows and none is usable."""
    items = {}
    for row in rows:
        item = _post_item(row)
        if item and (subreddit is None or row["subreddit"].lower() == subreddit.lower()):
            items.setdefault(item["id"], item)
    if rows and not items:
        raise monid.mismatch("posts without a usable id or from another subreddit")
    if len(items) < len(rows):
        notes.append(f"Skipped {len(rows) - len(items)} records that were repeated, unreadable or from another subreddit.")
    return list(items.values())


def _note_cuts(items, notes) -> bool:
    cut = sum(monid.is_cut(item["text"]) for item in items)
    if cut:
        notes.append(f"{cut} text(s) are cut by the source at 1000 characters and end with \u2026; the rest is on Reddit.")
    return bool(cut)


# --- search and list -------------------------------------------------------------------------

def search(session, query, sort, period, limit) -> dict:
    input_ = {"query": query, "sort": sort, "period": period, "limit": limit}
    notes = [SOURCE, f"Searched posts of this period: {period}. Posts are in the source's order for --sort {sort}."]
    body = {"query": query, "sort": sort, "postedWithin": PERIODS[period], "limit": limit}

    def check(output):
        monid.same_words(output, query)
        return _posts(monid.rows(output, "posts"), notes)
    try:
        items = session.run("/free/reddit/search", body, check, empty_ok=True) or []
    except monid.Failed as failure:
        return env.envelope(CHANNEL, "search", input_, monid.BACKEND, error=env.error(failure.code, failure.message),
                            meta={"attempts": session.attempts, "notes": notes})
    items = items[:limit]
    return env.envelope(CHANNEL, "search", input_, monid.BACKEND, items,
                        meta={"attempts": session.attempts, "notes": notes,
                              "truncated": "post_text" if _note_cuts(items, notes) else None})


def latest(session, input_) -> dict:
    """`reddit list` from Monid: one page of the newest posts."""
    name, limit, since = input_["subreddit"], input_["limit"], input_["since"]
    notes = [SOURCE]

    def check(output):
        if str(output.get("subreddit")).lower() != name.lower():
            raise monid.mismatch("another subreddit's posts")
        return _posts(monid.rows(output, "posts"), notes, subreddit=name)

    try:
        posts = session.run("/free/reddit/subreddit-posts", {"subreddit": name, "sort": "new", "limit": PAGE}, check)
    except monid.Failed as failure:
        return env.envelope(CHANNEL, "list", input_, monid.BACKEND, error=env.error(failure.code, failure.message),
                            meta={"attempts": session.attempts, "notes": notes})
    undated = [p for p in posts if since is not None and not p["published_at"]]
    if undated:
        notes.append(f"Left out {len(undated)} posts without a date: whether they are from the period is not known.")
        posts = [p for p in posts if p["published_at"]]
    start = dt.date.fromisoformat(since).isoformat() if since is not None else ""
    wanted = [p for p in posts if (p["published_at"] or "") >= start]
    items = wanted[:limit]
    truncated = "entries_unreadable" if undated else None
    truncated = "post_text" if _note_cuts(items, notes) else truncated
    dates = [p["published_at"] for p in posts if p["published_at"]]
    if dates:
        notes.append(f"The newest post here is from {max(dates)}. Posts are newest first.")
    if posts and len(wanted) == len(posts) and (since is not None or limit > PAGE):
        truncated = "monid_page"  # the page may end before the period or the number asked for does
        notes.append(f"Monid gives one page of at most {PAGE} posts, the oldest from {min(dates, default='an unknown date')}: "
                     "older posts were not read.")
    return env.envelope(CHANNEL, "list", input_, monid.BACKEND, items,
                        meta={"attempts": session.attempts, "notes": notes, "truncated": truncated})


# --- one thread ------------------------------------------------------------------------------

def _stub(post_id):
    """The post in an answer whose comments were read and whose post was not."""
    path = f"/comments/{post_id}/"
    return env.item(id="t3_" + post_id, url=reddit_archive.REDDIT + path, source=CHANNEL,
                    raw={"kind": "post", "attrs": {"id": "t3_" + post_id, "permalink": path}, "text": None})


def _read_post(session, post_id):
    def check(output):
        if output.get("id") != post_id:
            raise monid.mismatch("another post")
        item = _post_item(output)
        if item is None:
            raise monid.mismatch("a post without a title and a text")
        return item
    return session.run("/free/reddit/post", {"post": post_id}, check)


def _read_comments(session, post, wanted, pages, page_size):
    """(comments in thread order, whether the thread has more, unusable rows, the failure that ended the reading)."""
    post_id, path = post["id"][3:], post["raw"]["attrs"]["permalink"]
    items, skipped, cursor, cursors = {}, 0, None, set()

    def check(output):
        if output.get("postId") != post_id:
            raise monid.mismatch("another post's comments")
        return monid.rows(output, "comments"), output.get("nextCursor")

    for _ in range(pages):
        body = {"post": post_id, "limit": page_size or min(PAGE, wanted - len(items))}
        if cursor:
            body["cursor"] = cursor
        try:
            rows, cursor = session.run("/free/reddit/comments", body, check)
        except monid.Failed as failure:
            return list(items.values()), True, skipped, failure
        for row in rows:
            item = _comment_item(row, post_id, path)
            if item is None:
                skipped += 1
            else:
                items.setdefault(item["id"], item)
        if not isinstance(cursor, str) or not cursor:
            return list(items.values()), False, skipped, None
        if cursor in cursors:  # the source leads in a circle
            break
        cursors.add(cursor)
        if not page_size and len(items) >= wanted:
            break
    return list(items.values()), True, skipped, None


def _branch(comments, linked, most) -> list:
    """The linked comment, then replies to it (direct ones and theirs) among the comments read, `most` in all."""
    family, branch = {linked["id"]}, [linked]
    for item in comments:  # thread order: a parent comes before its replies
        if len(branch) < most and item["raw"]["attrs"]["parentid"] in family:
            family.add(item["id"])
            branch.append(item)
    return branch


def thread(session, input_, post_id, post=None) -> dict:
    """`reddit read` from Monid. `post`: the archive's item, when the archive had the post and only its comments are
    missing."""
    asked, comment_id = input_["comments"], input_.get("comment_id")
    notes, failed, truncated, error, post_failure = [SOURCE], [], None, None, None
    copied = post["engagement"]["comments"] if post else None  # the archive's count is old: never proof of "no more"

    def answer(items):
        return env.envelope(CHANNEL, "read", input_, monid.BACKEND, items, error=error,
                            meta={"attempts": session.attempts, "notes": notes, "failed": failed, "truncated": truncated})

    def fail(what, failure):
        failed.append({"input": what, "code": failure.code, "message": failure.message})

    total = None
    if post is None:
        try:
            post = _read_post(session, post_id)
            total = post["engagement"]["comments"]
            notes.append(TRANSLATED)
            if _note_cuts([post], notes):
                truncated = "post_text"
        except monid.Failed as failure:
            post_failure = failure
            if failure.final or not (asked or comment_id):
                error = env.error(failure.code, failure.message)
                return answer([])
    if not comment_id and (not asked or total == 0):
        notes.append("Comments were not requested." if not asked else "The post has no comments.")
        return answer([post])

    head = post or _stub(post_id)
    pages = min(MAX_PAGES, math.ceil(max(asked, 1) / PAGE)) if comment_id else MAX_PAGES
    comments, more, skipped, failure = _read_comments(session, head, asked, pages, PAGE if comment_id else None)
    if post_failure and not comments:
        reason = post_failure if failure and failure.missing else failure or post_failure
        error = env.error(reason.code, reason.message)
        return answer([])
    if post_failure:
        fail("post", post_failure)
        notes.append("The post itself did not come: only its comments are here.")
    if failure:
        fail("comments", failure)
        if not comments:
            notes.append("The comments did not come: Monid found none, though the thread may have them."
                         if failure.missing else "The comments did not come.")

    if comment_id:
        linked = next((c for c in comments if c["id"] == "t1_" + comment_id), None)
        if linked is None:
            read = f"it is not among the {len(comments)} comments read"
            error = (env.error(failure.code, f"comment {comment_id}: {read}; then: {failure.message}")
                     if failure and not failure.missing else env.error("not_found", f"comment {comment_id}: {read}"))
            return answer([head])
        linked["raw"]["linked"] = True
        selected = _branch(comments, linked, max(asked, 1))
        notes.append(f"Focused on comment t1_{comment_id}: the comment and the replies to it found among the "
                     f"{len(comments)} comments read.")
        if (more or skipped) and len(selected) < asked:
            truncated = "comments"
    else:
        selected = comments[:asked]
        of = (f" of {total}" if total is not None else "; how many the thread has is not known"
              + (f" (the archive's copy counted {copied})" if copied else ""))
        notes.append(f"Read {len(selected)} {'comment' if len(selected) == 1 else 'comments'}{of}.")
        if len(selected) < asked and (more or skipped or len(selected) < (total or copied or 0)):
            truncated = "comments"
    if selected:
        notes.append(ORDER)
    if skipped:
        notes.append(f"Skipped {skipped} comment(s) without a readable text.")
    if _note_cuts(selected, notes):
        truncated = truncated or "comment_text"
    return answer([head, *selected])
