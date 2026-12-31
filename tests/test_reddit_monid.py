"""Reddit with a Monid key: `reddit search`, and what `reddit read` and `reddit list` give when the archive does not.

Requirements, in the user's terms:
- The archive is asked first. When it fails or has nothing, Monid is asked for exactly what is missing; what the archive
  did give is never thrown away. When the link itself is wrong, Monid is not asked.
- An answer with a part missing is still an answer, and says so: which part, why, `partial`. Only an answer without the
  thing asked for is an error.
- Comments: as many as asked, up to four pages; never another thread's; no repeats. The answer says how many were read
  of how many. A link to a comment gives that comment and the replies to it, or says it was not found, and never gives
  strangers' comments instead.
- The post's text from Monid can be a machine translation: every such answer warns of it, the archive's never does.
- A text the source cut is marked as cut.
"""

import json

import pytest

from monid_fakes import Archive, Machine, Monid, down, limit, nothing, ok, output, refusal, run_of

FIRST, SECOND = output("reddit_comments_1"), output("reddit_comments_2")
ID = FIRST["postId"]  # a thread of 53 comments of which the source gives 33, in two pages, as recorded
POST = {**output("reddit_post"), "id": ID, "comments": 53, "text": "A short example text."}
TIMEOUT = {"data": None, "error": "Timeout. Maybe slow down a bit"}
ARCHIVE_POST = {"id": ID, "subreddit": "ExampleTown", "title": "An example title", "selftext": "The original text",
                "author": "example_author", "created_utc": 1798700000, "score": 5, "num_comments": 53, "is_self": True}


@pytest.fixture
def pc(tmp_path):
    return Machine(tmp_path / "hermes")


def post(**changes):
    return run_of({**POST, **changes})


def comments(rows, cursor=None, **changes):
    return run_of({"postId": ID, "comments": rows, "nextCursor": cursor, **changes})


def row(n, parent=None, depth=0, **changes):
    return {"id": f"c{n}", "author": "example", "text": f"comment {n}", "likes": 1, "replies": 0,
            "postedAt": "2026-12-31T10:00:00.000Z", "parentId": parent, "depth": depth, **changes}


def read(pc, *argv, monid, archive=None, target=ID):
    return pc.call("reddit", "read", *argv, "--", target, monid=monid, archive=archive or down())


def ids(result):
    return [item["id"] for item in result["items"]]


def notes(result):
    return " ".join(result["meta"]["notes"])


# --- one thread: every row of the plan's table ---------------------------------------------------------

def test_the_archive_is_down_and_monid_gives_everything(pc):
    server = Monid(post(comments=2), comments([row(1), row(2, "c1", 1)]))
    result, code = read(pc, monid=server)
    meta = result["meta"]
    assert code == 0 and result["error"] is None and ids(result) == ["t3_" + ID, "t1_c1", "t1_c2"]
    assert not meta["partial"] and meta["truncated"] is None and meta["failed"] == []
    assert (meta["sources"]["arctic-shift"]["status"], meta["sources"]["monid"]["status"]) == ("failed", "ok")
    assert meta["sources"]["monid"]["tries"] == 2 and "Read 2 comments of 2" in notes(result)
    assert "archive" in notes(result) and "HTTP 500" in notes(result) and "Arctic Shift archive copy" not in notes(result)
    head, _, reply = result["items"]
    assert head["url"] == f"https://www.reddit.com/r/ExampleTown/comments/{ID}/"
    assert head["title"] == POST["title"] and head["text"] == POST["text"]
    assert head["engagement"] == {"score": 7, "comments": 2} and head["published_at"] == "2026-11-06T07:08:00Z"
    assert reply["url"] == f"{head['url']}_/c2/" and reply["raw"]["attrs"]["parentid"] == "t1_c1"
    assert reply["raw"]["attrs"]["depth"] == "1"


def test_a_thread_the_source_shows_only_in_part_says_how_much_was_read(pc):
    server = Monid(post(), ok("reddit_comments_1"), ok("reddit_comments_2"))
    result, code = read(pc, monid=server)
    assert code == 0 and len(result["items"]) == 34 and len(set(ids(result))) == 34
    assert result["meta"]["truncated"] == "comments" and result["meta"]["partial"] and result["meta"]["failed"] == []
    assert "Read 33 comments of 53" in notes(result) and "thread order" in notes(result)
    assert server.inputs() == [{"post": ID}, {"post": ID, "limit": 25},
                               {"post": ID, "limit": 25, "cursor": FIRST["nextCursor"]}]


@pytest.mark.parametrize("second, code_", [(limit(), "rate_limited"), (refusal(500), "upstream_error"),
                                           (TimeoutError("x"), "timeout"), (nothing(), "not_found")])
def test_a_later_page_that_fails_leaves_the_pages_before_it(pc, second, code_):
    result, code = read(pc, monid=Monid(post(), ok("reddit_comments_1"), second))
    meta = result["meta"]
    assert code == 0 and result["error"] is None and len(result["items"]) == 26
    assert [f["code"] for f in meta["failed"]] == [code_] and meta["truncated"] == "comments" and meta["partial"]
    assert meta["sources"]["monid"] == {**meta["sources"]["monid"], "status": "ok", "error_code": code_, "tries": 3}


@pytest.mark.parametrize("answer, code_", [(nothing(), "not_found"), (limit(), "rate_limited"), (refusal(503), "upstream_error")])
def test_a_post_whose_comments_did_not_come_is_still_given(pc, answer, code_):
    result, code = read(pc, monid=Monid(post(), answer))
    assert code == 0 and result["ok"] and ids(result) == ["t3_" + ID]
    assert result["meta"]["failed"][0]["code"] == code_ and result["meta"]["partial"]
    assert "comments did not come" in notes(result)


def test_a_post_with_no_comments_costs_one_request_and_is_whole(pc):
    server = Monid(post(comments=0))
    result, code = read(pc, monid=server)
    assert code == 0 and server.paths == ["reddit/post"] and not result["meta"]["partial"]


def test_a_post_the_source_denies_while_its_comments_are_there(pc):
    # Recorded 01.01.2027: the post answered 404 three times out of three, its 33 comments came.
    result, code = read(pc, monid=Monid(nothing(), ok("reddit_comments_1"), ok("reddit_comments_2")))
    head = result["items"][0]
    assert code == 0 and result["error"] is None and len(result["items"]) == 34
    assert head["id"] == "t3_" + ID and head["url"] == f"https://www.reddit.com/comments/{ID}/"
    assert head["text"] is None and head["title"] is None and head["author"] is None
    assert [(f["input"], f["code"]) for f in result["meta"]["failed"]] == [("post", "not_found")] and result["meta"]["partial"]
    assert "Read 33 comments; how many the thread has is not known" in notes(result)
    assert "translation" not in notes(result)


def test_neither_post_nor_comments_is_not_found(pc):
    result, code = read(pc, monid=Monid(nothing(), nothing()))
    assert code == 1 and result["items"] == [] and result["error"]["code"] == "not_found"


@pytest.mark.parametrize("answer, code_", [(limit(), "rate_limited"), (refusal(500), "upstream_error"),
                                           (TimeoutError("x"), "timeout")])
def test_no_post_and_a_failure_on_the_comments_is_that_failure(pc, answer, code_):
    result, code = read(pc, monid=Monid(nothing(), answer))
    assert code == 1 and result["items"] == [] and result["error"]["code"] == code_


@pytest.mark.parametrize("answer, code_", [(limit(), "rate_limited"), (refusal(401), "config")])
def test_a_refusal_on_the_post_asks_nothing_more(pc, answer, code_):
    server = Monid(answer)
    result, _ = read(pc, monid=server)
    assert result["error"]["code"] == code_ and len(server.calls) == 1
    assert "HTTP 500" in notes(result)  # what the archive said is not lost
    assert set(result["meta"]["sources"]) == {"arctic-shift", "monid"}


# --- what the archive gave stays -----------------------------------------------------------------------

def tree_down():
    return Archive({"posts/ids": (200, {"data": [ARCHIVE_POST]}), "comments/tree": (500, b"")})


def test_an_archive_post_without_comments_gets_only_the_comments_from_monid(pc):
    server = Monid(ok("reddit_comments_1"), ok("reddit_comments_2"))
    result, code = read(pc, monid=server, archive=tree_down())
    assert code == 0 and server.paths == ["reddit/comments", "reddit/comments"]
    assert result["items"][0]["text"] == "The original text" and len(result["items"]) == 34
    assert "translation" not in notes(result) and "archive's copy" in notes(result)
    assert result["items"][1]["url"].startswith(f"https://www.reddit.com/r/ExampleTown/comments/{ID}/_/")


def test_an_archive_post_whose_comments_nobody_gave_is_kept_with_an_error(pc):
    result, code = read(pc, monid=Monid(refusal(503)), archive=tree_down())
    assert code == 1 and ids(result) == ["t3_" + ID] and result["items"][0]["text"] == "The original text"
    assert result["error"]["code"] == "upstream_error" and "Monid" in result["error"]["message"]
    assert "HTTP 500" in notes(result) and result["meta"]["partial"]


def test_the_archives_old_count_of_comments_is_not_believed(pc):
    # The archive copied the post before anyone answered it; its comment tree fails, live Reddit has comments.
    archive = Archive({"posts/ids": (200, {"data": [{**ARCHIVE_POST, "num_comments": 0}]}), "comments/tree": (500, b"")})
    result, code = read(pc, monid=Monid(comments([row(1), row(2)])), archive=archive)
    assert code == 0 and len(result["items"]) == 3 and "no comments" not in notes(result)
    archive = Archive({"posts/ids": (200, {"data": [{**ARCHIVE_POST, "num_comments": 3}]}), "comments/tree": (500, b"")})
    pages = [comments([row(n) for n in range(5 * k, 5 * k + 5)], f"cursor{k}") for k in range(4)]
    result, code = read(pc, monid=Monid(*pages), archive=archive)
    assert code == 0 and len(result["items"]) == 21 and result["meta"]["truncated"] == "comments"
    assert "of 3" not in notes(result)


def test_an_archive_post_of_which_monid_gave_fewer_comments_is_partial(pc):
    result, code = read(pc, monid=Monid(ok("reddit_comments_1"), ok("reddit_comments_2")), archive=tree_down())
    assert code == 0 and result["meta"]["truncated"] == "comments" and "53" in notes(result)


def test_a_thread_too_big_for_both_archive_ways_goes_to_monid(pc):
    archive = Archive({"posts/ids": (200, {"data": [ARCHIVE_POST]}), "comments/tree": (422, TIMEOUT),
                       "comments/search": (422, TIMEOUT)})
    result, code = read(pc, monid=Monid(ok("reddit_comments_1"), ok("reddit_comments_2")), archive=archive)
    assert code == 0 and len(result["items"]) == 34 and archive.paths == ["posts/ids", "comments/tree", "comments/search"]


def test_a_good_archive_answer_asks_monid_nothing(pc):
    tree = [{"kind": "t1", "data": {"id": "c1", "link_id": "t3_" + ID, "parent_id": "t3_" + ID, "body": "hello",
                                    "author": "a", "created_utc": 1798700100, "score": 2, "replies": ""}}]
    archive = Archive({"posts/ids": (200, {"data": [ARCHIVE_POST]}), "comments/tree": (200, {"data": tree})})
    result, code = read(pc, monid=Monid(), archive=archive)
    assert code == 0 and list(result["meta"]["sources"]) == ["arctic-shift"] and result["backend"] == "arctic-shift"
    assert "translation" not in notes(result)


def test_a_post_the_archive_does_not_have_yet_is_asked_of_monid(pc):
    archive = Archive({"posts/ids": (200, {"data": []})})
    result, code = read(pc, "--comments", "0", monid=Monid(post()), archive=archive)
    assert code == 0 and ids(result) == ["t3_" + ID]


@pytest.mark.parametrize("target", ["https://www.reddit.com/r/Python/s/AbCd1234", "https://example.org/post"])
def test_a_wrong_link_is_refused_without_asking_anyone(pc, target):
    result, code = read(pc, monid=Monid(), archive=Archive(), target=target)
    assert code == 2 and result["error"]["code"] == "usage"


def test_a_comment_of_another_post_is_the_links_fault_not_a_reason_to_ask_monid(pc):
    other = {"id": "c9", "link_id": "t3_other1", "parent_id": "t3_other1", "body": "x"}
    archive = Archive({"posts/ids": (200, {"data": [ARCHIVE_POST]}), "comments/tree": (200, {"data": [{"kind": "t1", "data": other}]})})
    result, code = read(pc, monid=Monid(), archive=archive, target=f"https://www.reddit.com/r/ExampleTown/comments/{ID}/x/c9/")
    assert code == 1 and result["error"]["code"] == "url_mismatch"


# --- how many comments ---------------------------------------------------------------------------------

@pytest.mark.parametrize("asked, limits, returned", [
    (0, [], 0), (1, [1], 1), (25, [25], 25), (30, [25, 5], 30), (50, [25, 25], 50), (200, [25, 25, 25, 25], 100)])
def test_pages_are_asked_only_as_far_as_the_number_wanted(pc, asked, limits, returned):
    rows = [row(n) for n in range(200)]
    pages = [comments(rows[25 * n:25 * n + size], f"cursor{n}") for n, size in enumerate(limits)]
    server = Monid(post(comments=200), *pages)
    result, code = read(pc, "--comments", str(asked), monid=server)
    assert code == 0 and [b.get("limit") for b in server.inputs()[1:]] == limits
    assert len(result["items"]) == 1 + returned
    assert result["meta"]["truncated"] == ("comments" if returned < asked else None)


def test_a_short_page_with_a_cursor_is_followed(pc):  # recorded: 10 comments of 25 asked, and more after them
    server = Monid(post(comments=12), comments([row(n) for n in range(10)], "next"), comments([row(10), row(11)]))
    result, code = read(pc, monid=server)
    assert code == 0 and len(result["items"]) == 13 and result["meta"]["truncated"] is None


def test_a_cursor_that_repeats_ends_the_reading_and_repeated_comments_are_dropped(pc):
    server = Monid(post(comments=40), comments([row(1), row(2)], "same"), comments([row(2), row(3)], "same"))
    result, code = read(pc, monid=server)
    assert code == 0 and ids(result)[1:] == ["t1_c1", "t1_c2", "t1_c3"] and result["meta"]["truncated"] == "comments"


def test_zero_comments_never_asks_for_comments_even_without_the_post(pc):
    server = Monid(nothing())
    result, code = read(pc, "--comments", "0", monid=server)
    assert code == 1 and result["error"]["code"] == "not_found" and server.paths == ["reddit/post"]


def test_unreadable_comments_are_skipped_and_counted(pc):
    rows = [row(1), row(2, text=None), {"id": None}, "x", row(3, id="NOT AN ID"), row(4, parentId=7)]
    result, code = read(pc, monid=Monid(post(comments=6), comments(rows)))
    assert code == 0 and ids(result)[1:] == ["t1_c1"] and "Skipped 5" in notes(result) and result["meta"]["partial"]


def test_unreadable_comments_make_the_answer_partial_when_the_total_is_unknown(pc):
    rows = [row(1), row(2, text=None), row(3, "c1", 1)]
    result, _ = read(pc, monid=Monid(nothing(), comments(rows)))
    assert result["meta"]["truncated"] == "comments"
    result, _ = read(pc, monid=Monid(post(comments=3), comments(rows)), target=linked("c1"))
    assert ids(result)[1:] == ["t1_c1", "t1_c3"] and result["meta"]["partial"]


# --- a link to a comment -------------------------------------------------------------------------------

def linked(comment):
    return f"https://www.reddit.com/r/ExampleTown/comments/{ID}/example/{comment}/"


def test_a_linked_comment_comes_first_with_its_own_replies_only(pc):
    rows = [row(1), row(2), row(3, "c2", 1), row(4, "c3", 2), row(5, "c1", 1), row(6, "c2", 1)]
    result, code = read(pc, monid=Monid(post(comments=6), comments(rows)), target=linked("c2"))
    assert code == 0 and ids(result) == ["t3_" + ID, "t1_c2", "t1_c3", "t1_c4", "t1_c6"]
    assert result["items"][1]["raw"]["linked"] is True and not result["meta"]["partial"]


def test_a_linked_comment_on_the_second_page_is_found(pc):
    wanted = SECOND["comments"][3]["id"]
    server = Monid(post(), ok("reddit_comments_1"), ok("reddit_comments_2"))
    result, code = read(pc, monid=server, target=linked(wanted))
    assert code == 0 and ids(result)[1] == "t1_" + wanted and [b.get("limit") for b in server.inputs()] == [None, 25, 25]


@pytest.mark.parametrize("asked", ["0", "1"])
def test_a_linked_comment_alone_is_one_page(pc, asked):
    rows = [row(1), row(2, "c1", 1)]
    server = Monid(post(comments=9), comments(rows, "more"))
    result, code = read(pc, "--comments", asked, monid=server, target=linked("c1"))
    assert code == 0 and ids(result) == ["t3_" + ID, "t1_c1"] and result["meta"]["truncated"] is None


@pytest.mark.parametrize("first", [post(), nothing()])
def test_a_linked_comment_that_is_not_there_gives_no_strangers_comments(pc, first):
    server = Monid(first, ok("reddit_comments_1"), ok("reddit_comments_2"))
    result, code = read(pc, monid=server, target=linked("zzz"))
    assert code == 1 and result["error"]["code"] == "not_found" and "33 comments read" in result["error"]["message"]
    assert ids(result) == ["t3_" + ID] and result["meta"]["partial"]


def test_a_linked_comment_missed_because_the_reading_broke_off_names_the_break(pc):
    result, code = read(pc, monid=Monid(post(), ok("reddit_comments_1"), limit()), target=linked("zzz"))
    assert code == 1 and result["error"]["code"] == "rate_limited" and ids(result) == ["t3_" + ID]


# --- someone else's data, cut and translated texts -----------------------------------------------------

@pytest.mark.parametrize("answers", [
    [post(id="other1"), comments([row(1)], postId="other1")], [post(id=""), comments([], postId="")],
    [post(id=None), comments([row(1)], postId=None)], [post(title=None, text=None), nothing()]])
def test_an_answer_about_another_post_is_dropped(pc, answers):
    result, code = read(pc, monid=Monid(*answers))
    assert code == 1 and result["items"] == [] and result["error"]["code"] == "upstream_error"


def test_the_translation_warning_is_there_with_brief_and_fields_too(pc):
    for extra in ([], ["--brief"], ["--fields", "id,text"]):
        result, _ = read(pc, *extra, monid=Monid(post(comments=1), comments([row(1)])))
        assert "machine translation" in notes(result) and "Do not quote" in notes(result)


@pytest.mark.parametrize("text, cut", [
    ("a" * 999 + "…", True), ("😀" * 499 + "a…", True),  # recorded: the source counts UTF-16 units
    ("a" * 900, False), ("Well…", False)])
def test_a_text_cut_by_the_source_is_marked(pc, text, cut):
    result, _ = read(pc, monid=Monid(post(text=text, comments=0)))
    assert (result["meta"]["truncated"] == "post_text") is cut and result["meta"]["partial"] is cut
    result, _ = read(pc, monid=Monid(post(comments=1), comments([row(1, text=text)])))
    assert (result["meta"]["truncated"] == "comment_text") is cut


# --- list ----------------------------------------------------------------------------------------------

LIST = output("reddit_list")


def listing(pc, *argv, monid, archive=None):
    return pc.call("reddit", "list", *argv, "--", "exampletown", monid=monid, archive=archive or down())


def test_a_list_from_monid(pc):
    server = Monid(ok("reddit_list"))
    result, code = listing(pc, "--limit", "5", monid=server)
    assert code == 0 and ids(result) == ["t3_" + p["id"] for p in LIST["posts"][:5]]
    assert server.inputs() == [{"subreddit": "exampletown", "sort": "new", "limit": 25}]
    first = result["items"][0]
    assert first["url"] == f"https://www.reddit.com/r/ExampleTown/comments/{LIST['posts'][0]['id']}/"
    assert first["author"] == LIST["posts"][0]["author"]["handle"] and first["source"] == "reddit"
    assert LIST["posts"][0]["postedAt"][:19] in notes(result)


@pytest.mark.parametrize("argv, truncated", [(["--limit", "25"], False), (["--limit", "100"], True), (["--limit", "1"], False),
                                             (["--since", "2020-01-01"], True)])
def test_a_list_longer_than_one_page_says_so(pc, argv, truncated):
    posts = [{**p, "text": "short"} for p in LIST["posts"]]
    result, code = listing(pc, *argv, monid=Monid(run_of({**LIST, "posts": posts})))
    assert code == 0 and result["meta"]["truncated"] == ("monid_page" if truncated else None)
    assert ("older posts were not read" in notes(result)) is truncated


def test_since_leaves_older_posts_out(pc):
    posts = [{**p, "text": "short", "postedAt": f"2026-12-{31 - n:02d}T00:00:00.000Z"} for n, p in enumerate(LIST["posts"][:25])]
    result, code = listing(pc, "--since", "2026-12-29", monid=Monid(run_of({**LIST, "posts": posts})))
    assert code == 0 and ids(result) == ["t3_" + p["id"] for p in posts[:3]] and result["meta"]["truncated"] is None


def test_since_takes_every_form_of_date_the_archive_takes(pc):
    posts = [{**p, "text": "short", "postedAt": f"2026-12-{31 - n:02d}T00:00:00.000Z"} for n, p in enumerate(LIST["posts"][:25])]
    result, code = listing(pc, "--since", "20261229", monid=Monid(run_of({**LIST, "posts": posts})))
    assert code == 0 and len(result["items"]) == 3


def test_since_leaves_out_posts_without_a_date_and_says_so(pc):
    posts = [{**p, "text": "short", "postedAt": date} for p, date in zip(
        LIST["posts"], ["2026-12-31T00:00:00.000Z", None, "yesterday", "2026-12-01T00:00:00.000Z"])]
    result, code = listing(pc, "--since", "2026-12-29", monid=Monid(run_of({**LIST, "posts": posts})))
    assert code == 0 and ids(result) == ["t3_" + posts[0]["id"]]
    assert "2 posts without a date" in notes(result) and result["meta"]["partial"]


def test_an_empty_archive_list_does_not_hide_a_bad_key(pc):
    result, code = listing(pc, archive=Archive({"posts/search": (200, {"data": []})}), monid=Monid(refusal(401)))
    assert code == 2 and result["error"]["code"] == "config" and "MONID_API_KEY" in result["error"]["message"]


def test_an_empty_archive_list_is_asked_of_monid(pc):
    result, code = listing(pc, archive=Archive({"posts/search": (200, {"data": []})}), monid=Monid(ok("reddit_list")))
    assert code == 0 and len(result["items"]) == 25


def test_an_empty_archive_list_stays_an_answer_when_monid_fails(pc):
    result, code = listing(pc, archive=Archive({"posts/search": (200, {"data": []})}), monid=Monid(refusal(503)))
    assert code == 66 and result["ok"] and result["meta"]["failed"][0]["code"] == "upstream_error"
    assert "no posts for this subreddit" in notes(result) and set(result["meta"]["sources"]) == {"arctic-shift", "monid"}


@pytest.mark.parametrize("answer, code_", [(nothing(), "not_found"), (refusal(503), "upstream_error"),
                                           (run_of({**LIST, "subreddit": "Another"}), "upstream_error"),
                                           (run_of({**LIST, "posts": [{**LIST["posts"][0], "subreddit": "Another"}]}), "upstream_error")])
def test_a_list_nobody_gave_is_monids_error_with_the_archives_in_a_note(pc, answer, code_):
    result, code = listing(pc, monid=Monid(answer))
    assert code == 1 and result["items"] == [] and result["error"]["code"] == code_ and "HTTP 500" in notes(result)


# --- search --------------------------------------------------------------------------------------------

def test_a_search_passes_its_words_order_and_period(pc):
    posts = [{**p, "text": "short"} for p in output("reddit_search")["posts"]]  # a cut answer gets no "read on" hint
    server = Monid(run_of({"query": "-ai  Пример", "posts": posts}))
    result, code = pc.call("reddit", "search", "--sort", "new", "--period", "week", "--limit", "7", "--", "-ai пример",
                           monid=server)
    assert code == 0 and len(result["items"]) == 7 and "week" in notes(result)
    assert server.inputs() == [{"query": "-ai пример", "sort": "new", "postedWithin": "this-week", "limit": 7}]
    assert result["meta"]["help"] == ['read.py reddit read "<url>"']


def test_a_search_covers_a_month_and_25_posts_by_default_and_marks_cut_texts(pc):
    server = Monid(ok("reddit_search_ru", query="пример"))
    result, code = pc.call("reddit", "search", "пример", monid=server)
    assert server.inputs()[0] == {"query": "пример", "sort": "relevance", "postedWithin": "this-month", "limit": 25}
    assert "month" in notes(result) and any("а" <= c <= "я" for c in result["items"][0]["text"])
    assert result["meta"]["truncated"] == "post_text" and "translation" not in notes(result)


@pytest.mark.parametrize("argv", [["--limit", "0", "--", "q"], ["--limit", "26", "--", "q"], ["  "], ["q" * 301],
                                  ["--sort", "hot", "--", "q"], ["--period", "hour", "--", "q"]])
def test_a_wrong_search_is_refused_without_a_request(pc, argv):
    result, code = pc.call("reddit", "search", *argv)
    assert code == 2 and result["error"]["code"] == "usage"


def test_unusable_rows_are_skipped_and_a_page_of_them_is_a_failure(pc):
    good = output("reddit_search")["posts"][0]
    bad = [{**good, "id": ""}, {**good, "id": None}, {**good, "subreddit": "../x"}, None, {**good}]
    result, code = pc.call("reddit", "search", "q", monid=Monid(run_of({"query": "q", "posts": [good, *bad]})))
    assert code == 0 and ids(result) == ["t3_" + good["id"]] and "Skipped 5" in notes(result)
    result, code = pc.call("reddit", "search", "q", monid=Monid(run_of({"query": "q", "posts": bad[:4]})))
    assert code == 1 and result["error"]["code"] == "upstream_error"


def test_only_known_fields_of_the_answer_are_passed_on(pc):
    posts = [{**p, "thumbnailUrl": "https://tracker.example.org/x", "extra": "surprise"} for p in output("reddit_search")["posts"]]
    result, _ = pc.call("reddit", "search", "q", monid=Monid(run_of({"query": "q", "posts": posts})))
    assert "surprise" not in json.dumps(result) and "tracker" not in json.dumps(result)
