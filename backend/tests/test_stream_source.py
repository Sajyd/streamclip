"""Parse live names / URLs into Streamlink targets."""

from app.services.stream_source import parse_live_input, streamlink_url


def test_twitch_handle_and_url() -> None:
    handle = parse_live_input("@XQC", "twitch")
    assert handle is not None
    assert handle.platform == "twitch"
    assert handle.channel == "xqc"
    assert handle.stream_url == "https://twitch.tv/xqc"

    url = parse_live_input("https://www.twitch.tv/shroud", None)
    assert url is not None
    assert url.channel == "shroud"

    full = parse_live_input("https://www.twitch.tv/themainmanswe", "youtube")
    assert full is not None
    assert full.platform == "twitch"
    assert full.channel == "themainmanswe"
    assert full.stream_url == "https://twitch.tv/themainmanswe"


def test_kick_tiktok_youtube() -> None:
    kick = parse_live_input("https://kick.com/Nickmercs", "twitch")
    assert kick is not None
    assert kick.platform == "kick"
    assert kick.channel == "Nickmercs"

    tiktok = parse_live_input("https://www.tiktok.com/@creator/live", None)
    assert tiktok is not None
    assert tiktok.platform == "tiktok"
    assert tiktok.channel == "creator"
    assert tiktok.stream_url == streamlink_url("tiktok", "creator")

    yt = parse_live_input("@MyChannel", "youtube")
    assert yt is not None
    assert yt.platform == "youtube"
    assert yt.stream_url.endswith("/@MyChannel/live")


def test_rejects_empty_and_garbage() -> None:
    assert parse_live_input("", "twitch") is None
    assert parse_live_input("no spaces here", "twitch") is None
