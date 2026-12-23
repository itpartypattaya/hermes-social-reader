"""Telegram through tg.i-c-a.su (1.5): the text of posts the web preview does not show, and public groups.

Requirements, in the user's terms:
- Two settings, `telegram_service` (text of hidden posts) and `telegram_groups` (public groups), on unless set to
  `false`; each turns off only its own part. Any value other than true or false is an error and nothing is asked:
  someone who wrote "false" in quotes meant it. The agent
  cannot turn either on or off: the flags the gate passes to the reader are refused when the agent gives them.
- t.me stays the first route. The service gets one request per call, only after t.me answered, and only for what t.me
  did not show: hidden posts of a channel whose web preview is open, or a name t.me shows as a group.
- A text from the service is used only when it belongs to the asked channel and the asked post; it is marked as coming
  from tg.i-c-a.su, in the text and in a note that survives --brief and --fields; a text the service has only in part
  is marked as not complete and makes the answer partial.
- When the service refuses, it is paused on its own: Telegram's web preview keeps working. A rate limit pauses it for
  what it asks and at least 10 minutes; a ban or another refusal for what it asks plus 25 hours; a server error, a
  timeout or an answer that is not JSON pauses nothing. While paused, hidden posts are read as in 1.3.2 and a group
  is refused without asking the service, and the pause stays as it was.
- What the service says in an error body (it lists earlier failed addresses of this IP) never reaches the answer.
- A group's messages come newest first with the person's first name and username only: no ids, last names, phone
  numbers or statuses. Service messages and copy-protected messages are left out and counted; a group whose owner
  forbids copying is not read.
"""

import contextlib
import io
import json
from http.client import HTTPMessage
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from rsrc import http
from rsrc.channels.x import x_helpers
from socialreader import entry, gate

FIXTURES = Path(__file__).parent / "fixtures" / "telegram"
NOW = 1_800_000_000.0
HIDDEN = "[post not shown: Telegram opens it only in its app]"
FROM_SERVICE = "[text from tg.i-c-a.su: Telegram's web preview does not show this post]"
FROM_SERVICE_PART = "[text from tg.i-c-a.su, not complete: Telegram's web preview does not show this post]"
FROM_PREVIEW = "[text from the post's link preview, about the first 1000 characters; the whole post opens in Telegram]"
POST_256 = f"""{FROM_SERVICE}

Sample heading of post 256 😍

First paragraph of post 256 with a

Read the guide (https://example.org/guide), bold words and a spoiler. Formula: E=mc^2

- first point
- [x] done point

1. step one
2. step two
   and more

> A quoted line

[photo] Photo caption 256

[file: plan.pdf]

More
Hidden details of 256

Last line of post 256."""
OFF = {"telegram_service": False, "telegram_groups": False}


def fixture(name):
    return (FIXTURES / name).read_bytes()


def service(name="service_channel.json", edit=None):
    data = json.loads(fixture(name))
    if edit:
        edit(data)
    return json.dumps(data).encode()


def headers(**values):
    message = HTTPMessage()
    for key, value in values.items():
        message[key.replace("_", "-")] = value
    return message


class Net:
    """t.me and tg.i-c-a.su for the reader: an answer per path (with the query for the service), every URL kept."""

    def __init__(self, tme, svc=None):
        self.tme, self.svc, self.urls = tme, svc, []

    def __call__(self, method, url, hdrs, body):
        self.urls.append(url)
        parts = urlsplit(url)
        if parts.netloc == "tg.i-c-a.su":
            if self.svc is None:
                pytest.fail(f"the service was asked: {url}")
            answer = self.svc(url) if callable(self.svc) else self.svc
            return answer if len(answer) == 3 else (answer[0], headers(), answer[1])
        assert parts.netloc == "t.me"
        key = parts.path + (f"?{parts.query}" if parts.query else "")
        name = self.tme.get(key)
        return (200, fixture(name)) if name else (302, b"")

    def asked(self):
        return [u for u in self.urls if urlsplit(u).netloc == "tg.i-c-a.su"]


def query(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


class InProcess:
    def __init__(self, net):
        self.net, self.argv = net, []

    def __call__(self, argv, env, timeout):
        self.argv.append(argv)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = entry.main(argv, entry.Context(environ={}, transport=self.net, sleep=lambda s: None))
        return code, out.getvalue().encode()


def gate_run(argv, home, net, settings=None, clock=NOW):
    home.mkdir(exist_ok=True)
    if settings is not None:
        (home / f"{gate.NAME}.json").write_text(json.dumps(settings), encoding="utf-8")
    reader = net if hasattr(net, "argv") else InProcess(net)  # a reader, or a network for the real one
    result, code = gate.run_action(argv, {"HERMES_HOME": str(home)}, reader=reader, clock=lambda: clock,
                                   sleep=lambda s: None)
    json.dumps(result)
    return result, code


def stops(home):
    path = home / "cache" / gate.NAME / "state.json"
    return json.loads(path.read_text(encoding="utf-8"))["stops"] if path.exists() else {}


def texts(result):
    return {i["id"].split("/")[-1]: i["text"] for i in result["items"]}


FEED = {"/s/sample_channel": "feed_hidden.html"}
ONE = {"/sample_channel/254?embed=1": "embed_hidden.html", "/s/sample_channel": "feed_hidden.html",
       "/sample_channel/254": "post_hidden.html"}
GROUP = {"/sample_group": "profile_group.html"}


# --- settings and the flags the gate passes ------------------------------------------------------------------

class Stand:
    """A reader that only records its argument list."""

    def __init__(self):
        self.argv = []

    def __call__(self, argv, env, timeout):
        self.argv.append(argv)
        return 66, (json.dumps({"ok": True, "channel": "telegram", "action": argv[1], "input": {}, "backend": "x",
                                "items": [], "meta": {"attempts": [], "notes": []}, "error": None}) + "\n").encode()


def flags(argv, home, settings=None):
    reader = Stand()
    result, _ = gate_run(argv, home, reader, settings)
    sent = reader.argv[0]
    return sent[:sent.index("--")], sent[sent.index("--"):], result


@pytest.mark.parametrize("settings, read, search", [
    (None, ["--service", "--groups"], ["--service"]),
    ({"telegram_service": False}, ["--groups"], []),
    ({"telegram_groups": False}, ["--service"], ["--service"]),
    (OFF, [], []),
    ({"telegram_service": True, "telegram_groups": True}, ["--service", "--groups"], ["--service"]),
])
def test_both_settings_are_on_unless_turned_off_and_each_turns_off_only_its_own(settings, read, search, tmp_path):
    before, after, _ = flags(["telegram", "read", "sample_channel"], tmp_path / "r", settings)
    assert [f for f in before if f in ("--service", "--groups")] == read and after == ["--", "sample_channel"]
    before, after, _ = flags(["telegram", "search", "--", "sample_channel", "--service"], tmp_path / "s", settings)
    assert [f for f in before if f in ("--service", "--groups")] == search and after == ["--", "sample_channel",
                                                                                          "--service"]
    before, _, _ = flags(["telegram", "comments", "sample_channel/5"], tmp_path / "c", settings)
    assert not {"--service", "--groups", "--service-paused"} & set(before)


@pytest.mark.parametrize("value", [0, 1, None, "true", "false", [], {}])
def test_a_setting_that_is_not_true_or_false_is_an_error_and_nothing_is_asked(value, tmp_path):
    reader = Stand()
    result, code = gate_run(["telegram", "read", "sample_channel"], tmp_path, reader,
                            {"telegram_service": value, "telegram_groups": False})
    assert reader.argv == [] and code == 2 and result["error"]["code"] == "config"
    assert "telegram_service" in result["error"]["message"]


@pytest.mark.parametrize("flag", [["--service"], ["--groups"], ["--service-paused", "2030-01-01T00:00:00Z"]])
def test_the_agent_cannot_pass_the_gates_own_flags(flag, tmp_path):
    reader = Stand()
    result, code = gate_run(["telegram", "read", *flag, "sample_channel"], tmp_path, reader)
    assert code == 2 and result["error"]["code"] == "usage" and reader.argv == []


# --- both off: 1.3.2 ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("argv, tme", [
    (["telegram", "read", "sample_channel", "--limit", "5"], FEED),
    (["telegram", "search", "sample_channel", "sample", "--limit", "5"], {"/s/sample_channel?q=sample": "feed_hidden.html"}),
    (["telegram", "read", "https://t.me/sample_channel/254"], ONE),
    (["telegram", "comments", "https://t.me/sample_channel/254"], {**ONE, "/sample_channel/254?embed=1&discussion=1&comments_limit=20": "discussion_off.html"}),
])
def test_with_both_settings_off_nothing_goes_to_the_service_and_nothing_more_to_t_me(argv, tme, tmp_path):
    net = Net(tme)
    result, _ = gate_run(argv, tmp_path, net, OFF)
    assert not net.asked() and not any("/s/" in u for u in net.urls[1:])
    assert HIDDEN in json.dumps(result) or FROM_PREVIEW in json.dumps(result)


def test_with_groups_off_a_group_is_not_found_without_asking_who_the_name_is(tmp_path):
    net = Net(GROUP)
    result, code = gate_run(["telegram", "read", "sample_group"], tmp_path, net, OFF)
    assert code == 1 and result["error"]["code"] == "not_found" and len(net.urls) == 1
    assert "telegram_groups" in result["error"]["message"]


# --- hidden posts ---------------------------------------------------------------------------------------------

def test_one_request_brings_the_text_of_every_hidden_post_of_a_feed_to_its_own_number(tmp_path):
    net = Net(FEED, (200, service()))
    result, code = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path, net)
    (asked,) = net.asked()
    assert urlsplit(asked).path == "/json/sample_channel" and query(asked) == {"limit": "4", "id": "256"}
    assert code == 0 and result["ok"] and result["backend"] == "t.me-preview"
    by = texts(result)
    assert by["256"] == POST_256
    assert by["254"] == f"{FROM_SERVICE}\n\nWhole text of post 254."
    assert by["253"] == f"{FROM_SERVICE_PART}\n\nBeginning of post 253, the service has only part of it."
    assert by["249"] == "[photo]\n\nSample text of post 249."  # t.me's own text is never replaced
    raw = {i["id"]: i["raw"] for i in result["items"]}
    assert raw["sample_channel/256"]["text_from"] == "tg.i-c-a.su" and "text_from" not in raw["sample_channel/249"]
    notes = " ".join(result["meta"]["notes"]).lower()
    assert "tg.i-c-a.su" in notes and "256, 254, 253" in notes and "not complete" in notes and "253" in notes
    assert result["meta"]["partial"] is True and result["meta"]["truncated"] == "post_text"
    assert not any("were not read" in n for n in result["meta"]["notes"])
    assert result["meta"]["sources"]["tg.i-c-a.su"]["status"] == "ok"


def test_a_whole_text_for_every_hidden_post_is_a_whole_answer(tmp_path):
    def whole(data):
        data["messages"][3]["rich_message"]["part"] = False
    result, _ = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path,
                         Net(FEED, (200, service(edit=whole))))
    assert result["meta"]["partial"] is False and result["meta"]["truncated"] is None


@pytest.mark.parametrize("edit, missing", [
    (lambda d: d["chats"][0].update(username="someone_else"), {"256", "254", "253"}),
    (lambda d: [m.update(peer_id=-1001111111111) for m in d["messages"] if m["id"] == 254], {"254"}),
    (lambda d: [m.pop("rich_message") for m in d["messages"] if m["id"] == 254], {"254"}),
    (lambda d: [m["rich_message"].update(blocks=[]) for m in d["messages"] if m["id"] == 254], {"254"}),
    (lambda d: d.update(messages=[m for m in d["messages"] if m["id"] != 254]), {"254"}),
    (lambda d: [m.update(noforwards=True) for m in d["messages"] if m["id"] == 254], {"254"}),
])
def test_a_text_that_is_not_of_the_asked_channel_and_post_is_not_used(edit, missing, tmp_path):
    result, code = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path,
                            Net(FEED, (200, service(edit=edit))))
    by = texts(result)
    assert {n for n, t in by.items() if t == HIDDEN} == missing and code == 0
    assert result["meta"]["partial"] is True
    (note,) = [n for n in result["meta"]["notes"] if "were not read" in n]
    assert all(n in note for n in missing)


def test_hidden_posts_further_apart_than_one_request_covers_are_named(tmp_path):
    def post(n, inner):
        return (f'<div class="tgme_widget_message_wrap"><div class="tgme_widget_message js-widget_message" '
                f'data-post="sample_channel/{n}">{inner}<a class="tgme_widget_message_date" '
                f'href="https://t.me/sample_channel/{n}"><time datetime="2026-01-01T00:00:00+00:00"></time></a>'
                f'</div></div>')
    hidden = ('<div class="message_media_not_supported_wrap"><div class="message_media_not_supported">'
              '<div class="message_media_not_supported_label">Please open Telegram</div></div></div>')
    page = ('<section class="tgme_channel_history js-message_history">' + post(256, hidden)
            + post(200, '<div class="tgme_widget_message_text js-message_text">shown</div>') + post(150, hidden)
            + "</section>").encode()

    def answer(method, url, hdrs, body):
        return (200, service()) if "tg.i-c-a.su" in url else (200, page)
    result, _ = gate_run(["telegram", "read", "sample_channel"], tmp_path, answer)
    by = texts(result)
    assert by["256"] == POST_256 and by["150"] == HIDDEN
    (note,) = [n for n in result["meta"]["notes"] if "were not read" in n]
    assert "150" in note and "100" in note


def test_one_hidden_post_asks_the_open_preview_then_the_service_and_not_the_link_preview(tmp_path):
    net = Net(ONE, (200, service()))
    result, code = gate_run(["telegram", "read", "https://t.me/sample_channel/254"], tmp_path, net)
    assert [urlsplit(u).path for u in net.urls] == ["/sample_channel/254", "/s/sample_channel", "/json/sample_channel"]
    assert query(net.asked()[0]) == {"limit": "1", "id": "254"}
    assert code == 0 and result["items"][0]["text"] == f"{FROM_SERVICE}\n\nWhole text of post 254."
    assert result["meta"]["partial"] is False and any("tg.i-c-a.su" in n for n in result["meta"]["notes"])


@pytest.mark.parametrize("svc", [(500, b"{}"), (200, b"<html>not json</html>"), (200, b'{"messages": "x"}'),
                                 (200, b"[]")])
def test_when_the_service_does_not_help_one_post_falls_back_to_its_link_preview(svc, tmp_path):
    net = Net(ONE, svc)
    result, code = gate_run(["telegram", "read", "https://t.me/sample_channel/254"], tmp_path, net)
    assert result["items"][0]["text"].startswith(FROM_PREVIEW) and code == 0 and result["error"] is None
    assert urlsplit(net.urls[-1]).path == "/sample_channel/254" and len(net.asked()) == 1
    assert any("tg.i-c-a.su" in n for n in result["meta"]["notes"]) and stops(tmp_path) == {}


def test_a_network_failure_of_the_service_pauses_nothing(tmp_path):
    def answer(method, url, hdrs, body):
        if "tg.i-c-a.su" in url:
            raise OSError("timed out")
        return Net(FEED)(method, url, hdrs, body)
    result, code = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path, answer)
    assert code == 0 and texts(result)["256"] == HIDDEN and stops(tmp_path) == {}


def test_a_hidden_message_of_a_group_by_its_link_never_goes_to_the_service(tmp_path):
    net = Net({"/sample_channel/254?embed=1": "embed_hidden.html", "/sample_channel/254": "post_hidden.html"},
              (200, service()))
    result, _ = gate_run(["telegram", "read", "https://t.me/sample_channel/254"], tmp_path, net,
                         {"telegram_groups": False})
    assert not net.asked() and result["items"][0]["text"].startswith(FROM_PREVIEW)


def test_a_long_text_from_the_service_is_cut_by_the_gate_and_says_so(tmp_path):
    def long(data):
        [m["rich_message"].update(blocks=[{"_": "pageBlockParagraph", "text": {"_": "textPlain", "text": "a" * 8158}}])
         for m in data["messages"] if m["id"] == 254]
    result, _ = gate_run(["telegram", "read", "https://t.me/sample_channel/254"], tmp_path,
                         Net(ONE, (200, service(edit=long))))
    text = result["items"][0]["text"]
    assert text.startswith(FROM_SERVICE) and "[cut by hermes-social-reader: 8000 of" in text


@pytest.mark.parametrize("flag", [["--brief"], ["--fields", "text"]])
def test_where_a_text_comes_from_survives_brief_and_fields(flag, tmp_path):
    result, _ = gate_run(["telegram", "read", "sample_channel", "--limit", "5", *flag], tmp_path,
                         Net(FEED, (200, service())))
    assert any("tg.i-c-a.su" in n and "256" in n for n in result["meta"]["notes"])


# --- pauses ---------------------------------------------------------------------------------------------------

BAN_BODY = json.dumps({"success": False, "errors": [{"message": "USERNAME_INVALID",
                                                     "url": "http://tg.i-c-a.su:9504/json/someones_secret_name",
                                                     "ts": 1797790187}, "Time to unlock access: 00:04:52"]}).encode()


@pytest.mark.parametrize("status, hdrs, seconds, code", [
    (429, {"Cache-Status": "TelegramRSS; fwd=bypass; detail=ban", "Retry-After": "292"}, 292 + 25 * 3600, "rate_limited"),
    (429, {"Cache-Status": "TelegramRSS; fwd=bypass; detail=flood-wait", "Retry-After": "30"}, 600, "rate_limited"),
    (429, {"Cache-Status": "TelegramRSS; fwd=bypass; detail=rate-limit", "Retry-After": "900"}, 900, "rate_limited"),
    (403, {"Cache-Status": "TelegramRSS; fwd=bypass; detail=error"}, 25 * 3600, "blocked"),
    (400, {"Retry-After": "soon"}, 25 * 3600, "blocked"),
    (429, {"Cache-Status": "TelegramRSS; detail=ban", "Retry-After": "999999999"}, 30 * 86400 + 25 * 3600, "rate_limited"),
])
def test_a_refusal_of_the_service_pauses_the_service_alone_for_its_own_time(status, hdrs, seconds, code, tmp_path):
    net = Net(FEED, (status, headers(**{k.replace("-", "_"): v for k, v in hdrs.items()}), BAN_BODY))
    result, rc = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path, net)
    assert rc == 0 and texts(result)["256"] == HIDDEN and result["error"] is None
    assert stops(tmp_path) == {"telegram service": {"until": NOW + seconds, "code": code, "since": NOW}}
    assert "someones_secret_name" not in json.dumps(result) and "9504" not in json.dumps(result)
    # Telegram itself goes on; the service is not asked while paused.
    later = Net(FEED, (200, service()))
    again, rc = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path, later, clock=NOW + 60)
    assert rc == 0 and not later.asked() and texts(again)["256"] == HIDDEN
    assert any("paused" in n and "tg.i-c-a.su" in n for n in again["meta"]["notes"])
    assert stops(tmp_path)["telegram service"]["until"] == NOW + seconds


def test_after_the_pause_the_service_is_asked_again(tmp_path):
    gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path,
             Net(FEED, (429, headers(Cache_Status="detail=rate-limit", Retry_After="5"), b"{}")))
    later = Net(FEED, (200, service()))
    result, _ = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path, later, clock=NOW + 601)
    assert len(later.asked()) == 1 and texts(result)["256"] == POST_256 and stops(tmp_path) == {}


def test_a_group_on_pause_is_refused_without_asking_and_the_pause_stays_as_it_was(tmp_path):
    gate_run(["telegram", "read", "sample_group"], tmp_path,
             Net(GROUP, (429, headers(Cache_Status="detail=ban", Retry_After="100"), BAN_BODY)))
    before = stops(tmp_path)
    assert set(before) == {"telegram service"}
    for minute in (1, 2):
        net = Net(GROUP, (200, service("service_group.json")))
        result, code = gate_run(["telegram", "read", "sample_group"], tmp_path, net, clock=NOW + 60 * minute)
        assert code == 1 and result["error"]["code"] == "rate_limited" and not net.asked()
        assert "paused" in result["error"]["message"] and stops(tmp_path) == before


def test_t_me_refusing_while_the_service_is_on_still_pauses_telegram(tmp_path):
    def answer(method, url, hdrs, body):
        return (429, b"") if "t.me" in url else pytest.fail("the service was asked")
    result, _ = gate_run(["telegram", "read", "sample_group"], tmp_path, answer)
    assert result["error"]["code"] == "rate_limited" and set(stops(tmp_path)) == {"telegram"}


# --- groups ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("profile", ["profile_none.html", "profile_bot.html", "profile_channel.html", None])
def test_a_name_that_is_not_a_group_is_not_found_and_never_goes_to_the_service(profile, tmp_path):
    net = Net({"/sample_group": profile} if profile else {})
    result, code = gate_run(["telegram", "read", "sample_group"], tmp_path, net)
    assert code == 1 and result["error"]["code"] == "not_found" and not net.asked()
    assert [urlsplit(u).path for u in net.urls] == (["/s/sample_group", "/sample_group"])
    assert stops(tmp_path) == {}


def group(tmp_path, *flag, edit=None, settings=None):
    net = Net(GROUP, (200, service("service_group.json", edit)))
    result, code = gate_run(["telegram", "read", "sample_group", *flag], tmp_path, net, settings)
    return net, result, code


def test_a_group_is_read_through_the_service_newest_first_with_people_named_by_first_name(tmp_path):
    net, result, code = group(tmp_path, "--limit", "20")
    (asked,) = net.asked()
    assert urlsplit(asked).path == "/json/sample_group" and query(asked) == {"limit": "20"}
    assert code == 0 and result["backend"] == "tg.i-c-a.su" and result["ok"]
    items = {i["id"]: i for i in result["items"]}
    assert list(items) == [f"sample_group/{n}" for n in (112, 111, 110, 109, 108, 107, 106, 105, 102, 101)]
    one = items["sample_group/112"]
    assert one["url"] == "https://t.me/sample_group/112" and one["author"] == "Alice"
    assert one["text"] == "Reply to Bob, with Bob named and **bold** <tag>"
    assert one["raw"]["kind"] == "message" and one["raw"]["reply_to_id"] == "110"
    assert one["raw"]["author_username"] == "alice_sample" and one["published_at"] == "2026-12-20T18:08:32Z"
    assert items["sample_group/110"]["raw"]["reply_to_id"] == "100"
    assert items["sample_group/110"]["text"] == "Bob's question [link](https://example.org/x)"
    assert items["sample_group/110"]["author"] == "Bob" and "author_username" not in items["sample_group/110"]["raw"]
    assert items["sample_group/111"]["author"] == "Other Channel"
    assert items["sample_group/111"]["raw"]["author_username"] == "other_channel"
    assert items["sample_group/109"]["author"] == "Sample Group"
    assert items["sample_group/108"]["author"] is None and items["sample_group/106"]["author"] is None
    assert items["sample_group/107"]["text"] == "[sticker]" and items["sample_group/107"]["author"] == "Carol"
    assert items["sample_group/107"]["raw"]["author_username"] == "carol_sample"
    assert items["sample_group/105"]["text"] == "[forwarded from Other Channel]\n\nForwarded words"
    assert items["sample_group/102"]["text"] == "[link card] Example page: https://example.org/page"
    assert items["sample_group/101"]["text"] == "[file: notes.txt]\n\nA file"
    notes = " ".join(result["meta"]["notes"])
    assert "tg.i-c-a.su" in notes and "1 service message" in notes and "copy" in notes
    dumped = json.dumps(result)
    for secret in ("111111111", "222222222", "Sample-Surname", "66000000000", "was_online", "userStatus",
                   "-1009876543210", "quoted words of 108", "tg://"):
        assert secret not in dumped


def test_before_asks_below_that_message_and_one_asks_nothing(tmp_path):
    net, result, code = group(tmp_path / "a", "--before", "111", "--limit", "3")
    assert query(net.asked()[0]) == {"limit": "3", "id": "110"}
    assert [i["id"] for i in result["items"]] == ["sample_group/110", "sample_group/109", "sample_group/108"]
    net, result, code = group(tmp_path / "b", "--before", "1")
    assert not net.asked() and code == 66 and result["items"] == [] and result["ok"]


def test_a_group_that_forbids_copying_is_not_read(tmp_path):
    net, result, code = group(tmp_path, edit=lambda d: d["chats"][0].update(noforwards=True))
    assert code == 1 and result["error"]["code"] == "blocked" and result["items"] == []
    assert stops(tmp_path) == {}


@pytest.mark.parametrize("edit", [lambda d: d["chats"][0].update(username="other_group"),
                                  lambda d: d["chats"][0].update(megagroup=False, broadcast=True)])
def test_an_answer_about_another_chat_is_an_error(edit, tmp_path):
    net, result, code = group(tmp_path, edit=edit)
    assert code == 1 and result["error"]["code"] == "upstream_error" and result["items"] == []


def test_a_group_search_is_still_not_found(tmp_path):
    net = Net({})
    result, code = gate_run(["telegram", "search", "sample_group", "words"], tmp_path, net)
    assert result["error"]["code"] == "not_found" and len(net.urls) == 1


# --- the production path --------------------------------------------------------------------------------------

def test_the_service_is_asked_over_https_with_our_agent_and_no_redirect(monkeypatch, capsys):
    seen = []

    def fake(method, url, hdrs, body, *, limit=None):
        seen.append((url, [v for k, v in (hdrs or {}).items() if k.lower() == "user-agent"]))
        if "tg.i-c-a.su" in url:
            return 302, headers(Location="https://example.org/"), b""
        return 200, HTTPMessage(), fixture("profile_group.html" if "/s/" not in url else "feed_hidden.html")

    monkeypatch.setattr(http, "single_hop_response", fake)
    entry.main(["telegram", "read", "--service", "--groups", "--limit", "5", "--", "sample_channel"],
               entry.Context(environ={}, sleep=lambda s: None))
    result = json.loads(capsys.readouterr().out)
    assert [urlsplit(u).netloc for u, _ in seen] == ["t.me", "tg.i-c-a.su"]
    assert seen[1][0].startswith("https://tg.i-c-a.su/json/sample_channel?")
    assert all(ua == [x_helpers.USER_AGENT] for _, ua in seen)
    assert result["ok"] and HIDDEN in json.dumps(result)


def test_in_a_forum_the_topic_a_message_sits_in_is_not_a_message_it_answers(tmp_path):
    def forum(data):
        header = {"_": "messageReplyHeader", "reply_to_scheduled": False, "forum_topic": True, "quote": False,
                  "reply_to_ephemeral": False, "reply_to_msg_id": 50}
        for message in data["messages"]:
            if message["id"] == 109:
                message["reply_to"] = dict(header)
            if message["id"] == 108:
                message["reply_to"] = dict(header, reply_to_msg_id=107, reply_to_top_id=50)
    _, result, _ = group(tmp_path, edit=forum)
    raw = {i["id"]: i["raw"] for i in result["items"]}
    assert raw["sample_group/109"]["reply_to_id"] is None and raw["sample_group/108"]["reply_to_id"] == "107"


# --- after the code review of part B (Codex, 21.12) -----------------------------------------------------------

def one_message(tmp_path, change):
    """The group read with message 112 changed by `change`; that message's item."""
    def edit(data):
        change(next(m for m in data["messages"] if m["id"] == 112), data)
    _, result, code = group(tmp_path, edit=edit)
    return next(i for i in result["items"] if i["id"] == "sample_group/112"), result


@pytest.mark.parametrize("html, text", [
    ('<a href="tg://user?id=12345678">[test]</a> said', "[test] said"),
    ('<a href="tg://user?id=12345678"></a>said', "said"),
    ('<a href="tg://user?id=12345678"><b>Bold</b> name</a> said', "**Bold** name said"),
    ("<a href='TG://user?id=12345678'>Name</a>", "Name"),
])
def test_a_link_to_a_person_never_carries_their_id(html, text, tmp_path):
    item, result = one_message(tmp_path, lambda m, d: m.update(message=html))
    assert item["text"].replace("\\[", "[").replace("\\]", "]") == text
    assert "12345678" not in json.dumps(result) and "tg:" not in json.dumps(result).lower()


def test_a_forward_from_a_hidden_person_does_not_name_them(tmp_path):
    item, result = one_message(tmp_path, lambda m, d: m.update(
        fwd_from={"_": "messageFwdHeader", "imported": False, "saved_out": False, "from_name": "Test Surname",
                  "date": 1}))
    assert item["text"].startswith("[forwarded]\n\n") and "Surname" not in json.dumps(result)


def test_an_incomplete_message_of_a_group_makes_the_answer_partial(tmp_path):
    rich = {"_": "richMessage", "rtl": False, "part": True, "photos": [], "documents": [],
            "blocks": [{"_": "pageBlockParagraph", "text": {"_": "textPlain", "text": "Start of a long message"}}]}
    item, result = one_message(tmp_path, lambda m, d: m.update(message="", rich_message=rich))
    assert item["text"].startswith("Start of a long message") and result["meta"]["partial"] is True
    assert result["meta"]["truncated"] == "post_text" and any("112" in n for n in result["meta"]["notes"])


def test_a_rich_message_the_plugin_cannot_read_falls_back_to_its_html(tmp_path):
    rich = {"_": "richMessage", "rtl": False, "part": False, "photos": [], "documents": [],
            "blocks": [{"_": "pageBlockSomethingNew", "items": []}]}
    item, result = one_message(tmp_path, lambda m, d: m.update(message="Plain words", rich_message=rich))
    assert "Plain words" in item["text"]


def test_a_quote_made_of_blocks_keeps_its_caption_and_an_unknown_inline_is_not_whole(tmp_path):
    def edit(data):
        post = next(m for m in data["messages"] if m["id"] == 254)
        post["rich_message"]["blocks"] = [
            {"_": "pageBlockBlockquoteBlocks", "collapsed": False, "blocks": [
                {"_": "pageBlockParagraph", "text": {"_": "textPlain", "text": "Quoted words"}}],
             "caption": {"_": "textConcat", "texts": [{"_": "textPlain", "text": "Someone "},
                                                       {"_": "textCustomEmoji", "document_id": 1, "alt": "👍"}]}}]
        post = next(m for m in data["messages"] if m["id"] == 256)
        post["rich_message"]["blocks"].append(
            {"_": "pageBlockParagraph", "text": {"_": "textSomethingNew", "text": {"_": "textPlain", "text": "x"}}})
    result, _ = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path, Net(FEED, (200, service(edit=edit))))
    by = texts(result)
    assert by["254"] == f"{FROM_SERVICE}\n\n> Quoted words\n> — Someone 👍"
    assert by["256"].startswith(FROM_SERVICE_PART)


@pytest.mark.parametrize("edit", [
    lambda d: d["chats"][0].update(username="renamed_channel",
                                   usernames=[{"_": "username", "editable": True, "active": False, "username": "sample_channel"}]),
    lambda d: d["chats"][0].update(broadcast=False, megagroup=True),
])
def test_a_text_comes_only_from_the_channel_itself_by_its_active_name(edit, tmp_path):
    result, _ = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path,
                         Net(FEED, (200, service(edit=edit))))
    assert {n for n, t in texts(result).items() if t == HIDDEN} == {"256", "254", "253"}


def test_a_page_of_another_channel_never_sends_the_asked_name_to_the_service(tmp_path):
    net = Net({"/s/other_name": "feed_hidden.html"}, (200, service()))
    result, code = gate_run(["telegram", "read", "other_name", "--limit", "5"], tmp_path, net)
    assert not net.asked() and stops(tmp_path) == {}
    # nor are that channel's posts passed off as the asked one's
    assert code == 1 and result["items"] == [] and result["error"]["code"] == "url_mismatch"
    assert "sample_channel" in result["error"]["message"]


def test_the_longest_ban_is_waited_out_with_its_reset_time(tmp_path):
    net = Net(FEED, (429, headers(Cache_Status="TelegramRSS; detail=ban", Retry_After=str(30 * 86400)), b"{}"))
    gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path, net)
    assert stops(tmp_path)["telegram service"]["until"] == NOW + 30 * 86400 + 25 * 3600


def test_a_search_gets_the_text_of_its_hidden_posts_in_one_request(tmp_path):
    net = Net({"/s/sample_channel?q=sample": "feed_hidden.html"}, (200, service()))
    result, _ = gate_run(["telegram", "search", "sample_channel", "sample", "--limit", "5"], tmp_path, net)
    assert len(net.asked()) == 1 and texts(result)["256"] == POST_256


def test_eleven_hidden_posts_come_in_one_request_each_to_its_number(tmp_path):
    hidden = ('<div class="message_media_not_supported_wrap"><div class="message_media_not_supported">'
              '<div class="message_media_not_supported_label">Please open Telegram</div></div></div>')
    page = '<section class="tgme_channel_history js-message_history">' + "".join(
        f'<div class="tgme_widget_message_wrap"><div class="tgme_widget_message js-widget_message" '
        f'data-post="sample_channel/{n}">{hidden}<a class="tgme_widget_message_date" '
        f'href="https://t.me/sample_channel/{n}"><time datetime="2026-01-01T00:00:00+00:00"></time></a></div></div>'
        for n in range(260, 238, -2)) + "</section>"

    def edit(data):
        data["messages"] = [dict(data["messages"][2], id=n, rich_message={
            "_": "richMessage", "part": False, "blocks": [{"_": "pageBlockParagraph", "text": {"_": "textPlain",
                                                                                              "text": f"Text {n}"}}]})
            for n in range(260, 238, -1)]
    calls = []

    def answer(method, url, hdrs, body):
        calls.append(url)
        return (200, service(edit=edit)) if "tg.i-c-a.su" in url else (200, page.encode())
    result, _ = gate_run(["telegram", "read", "sample_channel", "--limit", "11"], tmp_path, answer)
    assert [u for u in calls if "tg.i-c-a.su" in u] == [
        "https://tg.i-c-a.su/json/sample_channel?limit=21&id=260"]
    assert texts(result) == {str(n): f"{FROM_SERVICE}\n\nText {n}" for n in range(260, 238, -2)}
    assert result["meta"]["partial"] is False


def test_a_paused_group_read_says_the_service_was_not_asked(tmp_path):
    gate_run(["telegram", "read", "sample_group"], tmp_path,
             Net(GROUP, (429, headers(Cache_Status="detail=ban", Retry_After="100"), b"{}")))
    result, _ = gate_run(["telegram", "read", "sample_group"], tmp_path, Net(GROUP), clock=NOW + 60)
    assert not any("Read from" in n and "tg.i-c-a.su" in n for n in result["meta"]["notes"])


def test_a_service_refusal_note_does_not_say_telegram_is_free_when_it_is_paused_too(tmp_path):
    def answer(method, url, hdrs, body):
        if "tg.i-c-a.su" in url:
            return 429, headers(Cache_Status="detail=ban", Retry_After="1"), b"{}"
        if "/s/sample_channel?before" in url:
            return 429, b""
        return 200, fixture("feed_hidden.html")
    result, _ = gate_run(["telegram", "read", "sample_channel", "--limit", "20"], tmp_path, answer)
    assert set(stops(tmp_path)) == {"telegram", "telegram service"}
    assert not any("not paused" in n for n in result["meta"]["notes"])


# --- after the code review of part B (Fable, 21.12) -----------------------------------------------------------

def hidden_254(blocks):
    def edit(data):
        next(m for m in data["messages"] if m["id"] == 254)["rich_message"]["blocks"] = blocks
    return edit


@pytest.mark.parametrize("blocks, text, whole", [
    ([{"_": "pageBlockSomethingNew", "text": {"_": "textPlain", "text": "New words"}}], "New words", False),
    ([{"_": "pageBlockTable", "rows": []}], "[table]", False),
    ([{"_": "pageBlockPhoto", "photo_id": 1, "caption": {"_": "pageCaption", "text": {"_": "textPlain", "text": "View"},
                                                          "credit": {"_": "textPlain", "text": "Photo: Sample"}}}],
     "[photo] View — Photo: Sample", True),
    ([{"_": "pageBlockParagraph", "text": {"_": "textUrl", "text": {"_": "textPlain", "text": "Bob"},
                                           "url": "tg://user?id=12345678"}}], "Bob", True),
])
def test_what_the_service_text_holds_and_whether_it_is_whole(blocks, text, whole, tmp_path):
    result, _ = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path,
                         Net(FEED, (200, service(edit=hidden_254(blocks)))))
    assert texts(result)["254"] == f"{FROM_SERVICE if whole else FROM_SERVICE_PART}\n\n{text}"
    assert "12345678" not in json.dumps(result)


def test_a_channel_that_forbids_copying_gives_no_text_and_says_why(tmp_path):
    result, _ = gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path,
                         Net(FEED, (200, service(edit=lambda d: d["chats"][0].update(noforwards=True)))))
    assert texts(result)["256"] == HIDDEN and any("copying" in n for n in result["meta"]["notes"])


def test_a_reply_to_a_message_of_another_chat_is_no_reply_here_and_odd_messages_are_left_out(tmp_path):
    def edit(data):
        for m in data["messages"]:
            if m["id"] == 112:
                m["reply_to"]["reply_to_peer_id"] = -1001111111111
            if m["id"] == 111:
                m["_"] = "messageEmpty"
    _, result, _ = group(tmp_path, edit=edit)
    by = {i["id"]: i for i in result["items"]}
    assert by["sample_group/112"]["raw"]["reply_to_id"] is None and "sample_group/111" not in by


def test_a_huge_retry_after_is_the_longest_pause_not_none(tmp_path):
    net = Net(FEED, (429, headers(Cache_Status="detail=rate-limit", Retry_After="9" * 30), b"{}"))
    gate_run(["telegram", "read", "sample_channel", "--limit", "5"], tmp_path, net)
    assert stops(tmp_path)["telegram service"]["until"] == NOW + 30 * 86400


# --- names ending in "bot" (21.12): the service takes them for bots, refuses and counts it toward a ban ---------

def test_hidden_posts_of_a_channel_whose_name_ends_in_bot_never_go_to_the_service(tmp_path):
    page = fixture("feed_hidden.html").replace(b"sample_channel/", b"sample_newsbot/")
    def answer(method, url, hdrs, body):
        assert "tg.i-c-a.su" not in url, "the service was asked"
        return 200, page
    result, code = gate_run(["telegram", "read", "Sample_NewsBot", "--limit", "5"], tmp_path, answer)
    assert code == 0 and texts(result)["256"] == HIDDEN and stops(tmp_path) == {}
    assert any("bot" in n and "tg.i-c-a.su" in n for n in result["meta"]["notes"])


def test_a_group_whose_name_ends_in_bot_is_not_read_through_the_service(tmp_path):
    net = Net({"/sample_groupbot": "profile_group.html"}, (200, service("service_group.json")))
    result, code = gate_run(["telegram", "read", "sample_groupbot"], tmp_path, net)
    assert code == 1 and not net.asked() and result["error"]["code"] == "not_found"
    assert "bot" in result["error"]["message"] and stops(tmp_path) == {}
