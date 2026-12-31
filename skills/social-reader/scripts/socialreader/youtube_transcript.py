"""`youtube transcript`: the words of one video, through Monid on the user's own key. YouTube asks servers to sign in
before it shows them; Monid's reader does not need that."""

from rsrc import envelope as env
from rsrc.channels.youtube import WATCH, parse_video

from socialreader import monid

CHANNEL = "youtube"


def register(actions) -> None:
    """Adds `transcript` to the `youtube` actions."""
    p = actions.add_parser("transcript", help="the words of one video, on the user's own Monid key")
    p.add_argument("video", metavar="URL_OR_ID")
    p.add_argument("--lang", help="two-letter language code, such as ru (default: the video's own)")
    p.set_defaults(run=run_transcript, action="transcript")


def run_transcript(args, ctx) -> dict:
    number = parse_video(args.video)
    if number is None:
        return env.usage(CHANNEL, "transcript", f"not a YouTube video URL or ID: {args.video.strip()!r}")
    session, notes = monid.Session(ctx), ["Read from YouTube through Monid (monid.ai). Automatic subtitles can mishear words."]
    input_ = {"video": number, "lang": args.lang}
    body = {"video": number, **({"language": args.lang} if args.lang else {})}

    def check(output):
        if output.get("videoId") != number:
            raise monid.mismatch("another video's transcript")
        if not monid.text_of(output.get("text")):
            raise monid.mismatch("an empty transcript")
        return env.item(id=number, url=WATCH + number, text=output["text"], source=CHANNEL,
                        raw={"kind": "transcript", "language": monid.text_of(output.get("language"))})

    def answer(items=(), error=None):
        return env.envelope(CHANNEL, "transcript", input_, monid.BACKEND, items, error=error,
                            meta={"attempts": session.attempts, "notes": notes})
    try:
        item = session.run("/free/youtube/transcript", body, check)
    except monid.Failed as failure:
        return answer(error=env.error(failure.code, monid.NO_TRANSCRIPT if failure.missing else failure.message))
    language = item["raw"]["language"]
    if args.lang and (language or "").split("-")[0].lower() != args.lang:
        notes.append(f"Asked for {args.lang}, got {language or 'an unnamed language'}: the video may have no subtitles in "
                     f"{args.lang}.")
    return answer([item])
