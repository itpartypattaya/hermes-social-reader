"""TikTok and the transcripts, through Monid on the user's own key.

Requirements, in the user's terms:
- A video is named by its full link. A bare number, a short link or another site is refused before any request, and the
  message says which link is needed.
- `search`, `list`, `read` give the video's link, author, date, caption and counts; a count the source does not know is
  null, not 0. Data of another video or account is never given.
- `read` keeps the video when its comments do not come, and says when fewer comments came than there are.
- A transcript comes whole, up to 100 000 characters, in the text file as in the JSON file; a longer one says it was cut.
- A transcript in another language than asked for says so; the language of a TikTok one is not known, and that is said.
"""

import json
from pathlib import Path

import pytest

from monid_fakes import Machine, Monid, load, nothing, ok, output, refusal, run_of
from socialreader import tiktok_read

VIDEO = output("tiktok_video")
URL, NUMBER = VIDEO["url"], VIDEO["id"]
SPOKEN = output("tiktok_transcript")
SPOKEN_URL = f"https://www.tiktok.com/@example/video/{SPOKEN['videoId']}"


@pytest.fixture
def pc(tmp_path):
    return Machine(tmp_path / "hermes")


def notes(result):
    return " ".join(result["meta"]["notes"])


@pytest.mark.parametrize("value, expected", [
    (URL, URL), (URL.replace("https://www.", ""), URL), (URL + "?is_from_webapp=1&sender_device=pc", URL),
    (URL.replace("www.", "m.") + "/", URL), (URL.replace("/video/", "/photo/"), URL.replace("/video/", "/photo/"))])
def test_full_links_are_accepted_as_people_copy_them(value, expected):
    assert tiktok_read.parse_video(value) == (NUMBER, expected)


@pytest.mark.parametrize("value", [
    NUMBER, "https://vm.tiktok.com/ZMabcdef/", "https://vt.tiktok.com/ZSabcdef/", "https://www.tiktok.com/t/ZTabcdef/",
    "https://www.tiktok.com/@example", URL.replace("tiktok.com", "tiktok.com.example.org"), "https://example.org/?u=" + URL, ""])
def test_anything_but_a_full_video_link_is_refused_without_a_request(pc, value):
    for action in ("read", "transcript"):
        result, code = pc.call("tiktok", action, value)
        assert code == 2 and result["error"]["code"] == "usage" and "tiktok.com/@<author>/video/" in result["error"]["message"]


def test_one_video_with_its_comments(pc):
    server = Monid(ok("tiktok_video"), ok("tiktok_comments"))
    result, code = pc.call("tiktok", "read", URL, monid=server)
    video, first = result["items"][:2]
    assert code == 0 and len(result["items"]) == 21 and not result["meta"]["partial"]
    assert server.inputs() == [{"video": URL}, {"video": URL, "limit": 20}]
    assert (video["id"], video["url"], video["author"], video["text"]) == (NUMBER, URL, VIDEO["author"]["handle"], VIDEO["text"])
    assert video["engagement"] == {"likes": 51735, "comments": 1463, "shares": 3553, "views": 305091}
    assert video["published_at"] == VIDEO["postedAt"] and video["raw"]["duration_seconds"] == 25
    recorded = output("tiktok_comments")["comments"][0]
    assert (first["text"], first["author"], first["url"]) == (recorded["text"], recorded["author"], URL)
    assert first["engagement"] == {"likes": 1769, "replies": 270} and "Replies are not read" in notes(result)


@pytest.mark.parametrize("asked, total, replies, partial", [(20, 3, 0, False), (20, 30, 28, False), (20, 30, 0, True), (2, 30, 0, False)])
def test_fewer_comments_than_there_are_is_said(pc, asked, total, replies, partial):
    rows = [{**c, "replies": replies if n == 0 else 0} for n, c in enumerate(output("tiktok_comments")["comments"][:3])][:asked]
    server = Monid(ok("tiktok_video", comments=total), ok("tiktok_comments", comments=rows))
    result, code = pc.call("tiktok", "read", "--comments", str(asked), URL, monid=server)
    assert code == 0 and result["meta"]["partial"] is partial


@pytest.mark.parametrize("argv, total", [(["--comments", "0"], 9), ([], 0)])
def test_no_comments_wanted_or_none_there_is_one_request(pc, argv, total):
    server = Monid(ok("tiktok_video", comments=total))
    result, code = pc.call("tiktok", "read", *argv, URL, monid=server)
    assert code == 0 and len(server.calls) == 1 and not result["meta"]["partial"]


@pytest.mark.parametrize("answer, code_", [(nothing(), "not_found"), (refusal(503), "upstream_error"),
                                           (ok("tiktok_comments", videoId="7000000000000000001"), "upstream_error")])
def test_a_video_whose_comments_did_not_come_is_still_given(pc, answer, code_):
    result, code = pc.call("tiktok", "read", URL, monid=Monid(ok("tiktok_video"), answer))
    assert code == 0 and [i["id"] for i in result["items"]] == [NUMBER] and result["meta"]["partial"]
    assert result["meta"]["failed"][0]["code"] == code_ and "comments did not come" in notes(result)


OTHER = "7000000000000000001"


@pytest.mark.parametrize("changes", [{"id": OTHER, "url": URL.replace(NUMBER, OTHER)}, {"id": OTHER}, {"id": ""}, {"id": None}, {"url": "https://example.org/x"}, {"url": None}])
def test_another_video_is_never_given(pc, changes):
    result, code = pc.call("tiktok", "read", URL, monid=Monid(ok("tiktok_video", **changes)))
    assert code == 1 and result["items"] == [] and result["error"]["code"] == "upstream_error"


def test_search(pc):
    server = Monid(ok("tiktok_search", query="-пример"))
    result, code = pc.call("tiktok", "search", "--period", "3months", "--sort", "likes", "--limit", "5", "--", "-пример", monid=server)
    assert code == 0 and len(result["items"]) == 5
    assert server.inputs() == [{"query": "-пример", "sortBy": "most-liked", "limit": 5, "postedWithin": "last-3-months"}]
    assert result["meta"]["help"] == ['read.py tiktok read "<url>"']  # the number alone would be refused
    assert "thumb" not in json.dumps(result)


def test_search_by_default_is_twenty_videos_of_any_time_and_unknown_counts_are_null(pc):
    videos = [{**v, "likes": None, "postedAt": None} for v in output("tiktok_search")["videos"]]
    server = Monid(ok("tiktok_search", query="example", videos=[*videos, videos[0], {"id": "1"}]))
    result, code = pc.call("tiktok", "search", "example", monid=server)
    assert server.inputs() == [{"query": "example", "sortBy": "relevance", "limit": 20}]
    assert code == 0 and len(result["items"]) == 20 and "Skipped 2" in notes(result)
    assert result["items"][0]["engagement"]["likes"] is None and result["items"][0]["published_at"] is None


@pytest.mark.parametrize("name", ["{}", "@{}", "https://www.tiktok.com/@{}", "tiktok.com/@{}?lang=en"])
def test_a_list_takes_the_author_as_people_write_it(pc, name):
    handle = output("tiktok_videos")["handle"]
    server = Monid(ok("tiktok_videos"))
    result, code = pc.call("tiktok", "list", "--limit", "3", "--", name.format(handle), monid=server)
    assert code == 0 and len(result["items"]) == 3 and "Pinned" in notes(result)
    assert server.inputs() == [{"handle": handle, "limit": 3}]


def test_another_accounts_videos_are_never_given(pc):
    result, code = pc.call("tiktok", "list", "someone", monid=Monid(ok("tiktok_videos")))
    assert code == 1 and result["items"] == []
    own = output("tiktok_videos")
    other = {**own["videos"][0], "id": OTHER, "url": f"https://www.tiktok.com/@someone/video/{OTHER}"}
    result, code = pc.call("tiktok", "list", own["handle"], monid=Monid(ok("tiktok_videos", videos=[other, *own["videos"][1:3]])))
    assert code == 0 and [i["id"] for i in result["items"]] == [v["id"] for v in own["videos"][1:3]] and "Skipped 1" in notes(result)
    result, code = pc.call("tiktok", "list", own["handle"], monid=Monid(ok("tiktok_videos", videos=[other])))
    assert code == 1 and result["items"] == []


def test_a_search_for_other_words_is_never_given(pc):
    result, code = pc.call("tiktok", "search", "example", monid=Monid(ok("tiktok_search", query="other")))
    assert code == 1 and result["items"] == [] and result["error"]["code"] == "upstream_error"


@pytest.mark.parametrize("argv", [
    ["search", "--limit", "21", "q"], ["search", "--limit", "0", "q"], ["search", " "], ["search", "q" * 201],
    ["search", "--period", "year", "q"], ["list", "--limit", "11", "example"], ["list", "https://example.org/@example"],
    ["list", "two words"], ["read", "--comments", "21", URL], ["read", "--comments", "-1", URL]])
def test_values_outside_the_limits_are_refused_without_a_request(pc, argv):
    result, code = pc.call("tiktok", *argv)
    assert code == 2 and result["error"]["code"] == "usage"


# --- transcripts ---------------------------------------------------------------------------------------

def unwrap(text):
    """The item's text as a reader of the text file sees it, its long lines joined again."""
    body = text.split("\ntext:\n")[1].split("\nsource:")[0]
    return body.replace("\n+ ", "").removeprefix("| ")


def test_a_long_transcript_is_whole_in_both_files(pc):
    spoken = output("youtube_transcript")
    assert len(spoken["text"]) == 12183  # as recorded: 12 minutes of Russian speech, longer than a post's limit
    server = Monid(ok("youtube_transcript"))
    result, code = pc.call("youtube", "transcript", "https://youtu.be/EXAMPLEvid0", monid=server)
    (item,) = result["items"]
    text_file = next(pc.home.rglob("results/*.txt"))
    assert code == 0 and item["text"] == spoken["text"] and not result["meta"]["partial"]
    assert unwrap(Path(text_file).read_text(encoding="utf-8")) == spoken["text"]
    assert item["url"] == "https://www.youtube.com/watch?v=EXAMPLEvid0" and item["raw"]["language"] == "ru"
    assert server.inputs() == [{"video": "EXAMPLEvid0"}] and "segments" not in json.dumps(result)


def test_a_transcript_past_the_limit_says_it_was_cut(pc):
    for size, cut in ((100_000, False), (100_001, True)):
        result, code = pc.call("youtube", "transcript", "EXAMPLEvid0", monid=Monid(ok("youtube_transcript", text="a" * size)))
        assert code == 0 and result["meta"]["partial"] is cut
        assert ("the transcript at 100000" in notes(result)) is cut


@pytest.mark.parametrize("asked, got, said", [("ru", "ru", False), ("en", "en-US", False), ("en", "ru", True), ("en", None, True)])
def test_another_language_than_asked_is_said(pc, asked, got, said):
    server = Monid(ok("youtube_transcript", language=got))
    result, code = pc.call("youtube", "transcript", "--lang", asked.upper(), "EXAMPLEvid0", monid=server)
    assert code == 0 and server.inputs() == [{"video": "EXAMPLEvid0", "language": asked}]
    assert (f"Asked for {asked}" in notes(result)) is said


@pytest.mark.parametrize("argv", [["--lang", "rus", "EXAMPLEvid0"], ["https://www.youtube.com/playlist?list=PL1"], ["https://vimeo.com/1"]])
def test_a_wrong_youtube_transcript_request_is_refused_without_a_request(pc, argv):
    result, code = pc.call("youtube", "transcript", *argv)
    assert code == 2 and result["error"]["code"] == "usage"


def test_a_tiktok_transcript(pc):
    server = Monid(ok("tiktok_transcript"))
    result, code = pc.call("tiktok", "transcript", SPOKEN_URL, monid=server)
    (item,) = result["items"]
    assert code == 0 and item["text"] == SPOKEN["text"] and item["url"] == SPOKEN_URL
    assert server.inputs() == [{"video": SPOKEN_URL}] and "language" in notes(result) and "language" not in item["raw"]


@pytest.mark.parametrize("changes", [{"text": ""}, {"text": "  \n"}, {"text": None}, {"videoId": "x"}, {"videoId": None}])
def test_an_empty_transcript_or_another_videos_is_a_failure(pc, changes):
    for argv, name in ((("youtube", "transcript", "EXAMPLEvid0"), "youtube_transcript"),
                       (("tiktok", "transcript", SPOKEN_URL), "tiktok_transcript")):
        result, code = pc.call(*argv, monid=Monid(run_of({**load(name)["output"], **changes})))
        assert code == 1 and result["items"] == [] and result["error"]["code"] == "upstream_error"
