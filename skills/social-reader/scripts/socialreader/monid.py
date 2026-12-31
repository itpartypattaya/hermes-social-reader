"""Monid (monid.ai): the optional second source, on the user's own key. Only its free tools, never a paid one.

Two rules keep a call from costing money: the paths are a fixed table of `/free/` tools, and every call carries
`maxCost: 0` (Monid refuses a paid run with it). A third notices it if they fail: the `cost` of every run is read, and a
run that cost anything stops this source until the user's `doctor --reset`; its data is not returned.

One call, one try: every call, an empty one too, uses up the user's hourly limit. Nothing the server writes (its
error texts, hints, run and workspace ids, headers) goes further than this module: messages are worded here, so a key
echoed by the server cannot reach an answer.
"""

import http.client
import json
import math

from rsrc import envelope as env
from rsrc import http as web
from rsrc.channels.x.x_helpers import USER_AGENT

BACKEND = "monid"
KEY_ENV = "MONID_API_KEY"
SECONDS_ENV = "SOCIAL_READER_SECONDS"  # how long this process may take, from the gate
RUN_URL = "https://api.monid.ai/v1/run"
PROVIDER = "sft"
PATHS = frozenset({
    "/free/reddit/search", "/free/reddit/subreddit-posts", "/free/reddit/post", "/free/reddit/comments",
    "/free/tiktok/search", "/free/tiktok/videos", "/free/tiktok/video", "/free/tiktok/comments",
    "/free/tiktok/transcript", "/free/youtube/transcript",
})
DEFAULT_SECONDS = 125  # only when started without the gate
CALL_SECONDS, LEAST_SECONDS = 45, 10  # the longest one call may take; the least time worth starting one with
MINUTE, HOUR, DAY = 60, 3600, 86400
LONGEST_PAUSE = 25 * HOUR
CUT_FROM = 990  # the source cuts long texts at 1000 UTF-16 units and ends them with an ellipsis

NO_TRANSCRIPT = "the video has no subtitles, or Monid did not find them"
UNREADABLE = "Monid's answer has changed its format, so this plugin cannot read it; an update of the plugin may help"


class Failed(Exception):
    """A call that gave no data. `missing`: the run ended in the source's own "nothing found". `final`: another call now
    would fail the same way (a limit, a bad key, a charge, no time), so the action makes none."""

    def __init__(self, code, message, *, missing=False, final=False, pause=None, charged=False):
        super().__init__(message)
        self.code, self.message, self.missing, self.final = code, message, missing, final
        self.pause, self.charged = pause, charged


def transport(method, url, headers, body, timeout):
    """(status, headers, body); a redirect is not followed, so the key goes to one host only."""
    return web._decoded(method, *web._open(web._no_redirects, method, url, headers, body, timeout=timeout))


def available(ctx) -> bool:
    """The gate gives the key to this process only when Monid may be asked now."""
    return bool(ctx.environ.get(KEY_ENV))


class Session:
    """The Monid calls of one action. Made when the action starts: the time limit counts from there."""

    def __init__(self, ctx):
        self._key = ctx.environ.get(KEY_ENV) or ""
        self._send, self._clock = ctx.monid, ctx.clock
        self._ends = self._clock() + float(ctx.environ.get(SECONDS_ENV) or DEFAULT_SECONDS)
        self.attempts = []

    def run(self, path, body, check, *, empty_ok=False):
        """`check(output)` for one finished run. `check` raises Failed for an answer to another question. With
        `empty_ok` the source's "nothing found" is an answer (None), not a failure."""
        if path not in PATHS:
            raise ValueError(f"not a free tool: {path}")
        left = self._ends - self._clock()
        if left < LEAST_SECONDS:
            self.attempts.append(env.attempt(BACKEND, "timeout", 0, 0))
            raise Failed("timeout", "no time was left for another Monid request", final=True)
        started = self._clock()
        outcome, extra = "ok", {}
        try:
            return check(self._ask(path, body, min(CALL_SECONDS, left)))
        except Failed as failure:
            if failure.missing and empty_ok:
                outcome = "no_results"
                return None
            outcome = failure.code
            if failure.pause:
                extra["pause_seconds"] = failure.pause
            if failure.charged:
                extra["charged"] = True
            raise
        finally:
            self.attempts.append({**env.attempt(BACKEND, outcome, 1, round((self._clock() - started) * 1000)), **extra})

    def _ask(self, path, body, timeout):
        payload = {"provider": PROVIDER, "endpoint": path, "input": {"body": body}, "maxCost": 0}
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json",
                   "Accept": "application/json", "User-Agent": USER_AGENT}
        try:
            status, answer_headers, data = self._send("POST", RUN_URL, headers, json.dumps(payload).encode(), timeout)
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
                raise Failed("timeout", f"Monid did not answer within {timeout:.0f} s") from None
            raise Failed("network_error", f"Monid could not be reached ({type(exc).__name__})") from None
        except web.HttpError:
            raise Failed("upstream_error", "Monid's answer could not be decoded") from None
        try:
            answer = json.loads(data)
        except (ValueError, RecursionError):
            answer = None
        if isinstance(answer, dict) and answer.get("runId"):
            return _finished(status, answer)
        raise _refused(status, answer_headers, answer if isinstance(answer, dict) else {})


def _finished(status, answer):
    """The output of a run that Monid started; its cost is checked before anything else."""
    cost = answer.get("cost")
    value = cost.get("value") if isinstance(cost, dict) else None
    known = type(value) in (int, float) and math.isfinite(value)
    if known and value != 0:
        raise Failed("config", "a Monid request that should be free cost money; its data was dropped", final=True, charged=True)
    # A run still going, or stopped before the source answered, has no cost yet (Monid's schema); a finished one must.
    if not known and (cost is not None or answer.get("status") in ("COMPLETED", None)):
        raise Failed("upstream_error", UNREADABLE + " (no cost in it)", final=True, pause=DAY)
    source = answer.get("providerResponse")
    code = source.get("httpStatus") if isinstance(source, dict) else None
    if answer.get("status") == "COMPLETED":
        if code == 404:
            raise Failed("not_found", "Monid found nothing for this; its answer is sometimes wrong", missing=True)
        if code == 429:
            raise Failed("upstream_error", "the source behind Monid is overloaded now; try again later")
        if status == code == 200 and answer.get("outcome") == "SUCCEEDED" and isinstance(answer.get("output"), dict):
            return answer["output"]
    raise Failed("upstream_error", f"Monid did not finish the request (HTTP {status}); try again later")


def _refused(status, headers, answer) -> Failed:
    """Why Monid started no run. Such an answer has no cost, and that is right."""
    reason = answer.get("errorCode")
    if status == 429:
        wait = _retry_after(headers)
        return Failed("rate_limited", "Monid's free limit is used up (50 requests an hour and 200 a day on social sites, "
                      f"shared by everything on the user's account); it is open again in about {math.ceil(wait / 60)} min",
                      final=True, pause=wait)
    if status == 400 and reason == "VALIDATION_FAILED":
        return Failed("usage", "Monid does not accept this input: check the link or the name", final=True)
    if status == 400 and reason == "MAX_COST_EXCEEDED":
        return Failed("upstream_error", "this Monid tool is no longer free, so it was not run and nothing was spent",
                      final=True)
    if status == 401:
        return Failed("config", f"Monid does not accept the key in {KEY_ENV}: it is wrong, expired or revoked; the user "
                      "makes a new one at monid.ai", final=True)
    if status in (402, 403):
        return Failed("config", f"Monid refused this key (HTTP {status}); the user checks in their Monid account that the "
                      "key may start runs (runs:create)", final=True)
    if status in (404, 410):
        return Failed("upstream_error", "Monid has removed this tool; an update of the plugin may help", final=True)
    return Failed("upstream_error", f"Monid is not working now (HTTP {status}); try again later")


def _retry_after(headers) -> int:
    value = next((v for k, v in headers.items() if k.lower() == "retry-after"), "")
    if not (isinstance(value, str) and value.isascii() and value.isdecimal()):
        return HOUR
    return min(max(int(value[:9]), MINUTE), LONGEST_PAUSE)


def mismatch(what) -> Failed:
    return Failed("upstream_error", f"Monid returned {what}, not what was asked for; its data was dropped")


def rows(output, name) -> list:
    """The list `name` of an output; Failed when the answer has none."""
    value = output.get(name)
    if not isinstance(value, list):
        raise Failed("upstream_error", UNREADABLE)
    return value


def same_words(output, query) -> None:
    """Failed when a search answers other words than `query`: Monid repeats the words it searched for."""
    def plain(text):
        return " ".join(text.split()).casefold()
    if isinstance(output.get("query"), str) and plain(output["query"]) != plain(query):
        raise mismatch("a search for other words")


def text_of(value):
    return value if isinstance(value, str) and value.strip() else None


def count_of(value):
    return value if type(value) is int and value >= 0 else None


def is_cut(text) -> bool:
    """The source cut this text."""
    return bool(text) and text.endswith("\u2026") and len(text.encode("utf-16-le", "surrogatepass")) // 2 >= CUT_FROM
