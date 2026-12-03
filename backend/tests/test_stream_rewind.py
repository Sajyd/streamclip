"""Rewind / DVR pull plan resolution."""

from app.services import stream_rewind


def test_twitch_uses_recording_vod_when_present(monkeypatch) -> None:
    monkeypatch.setattr(stream_rewind, "_twitch_recording_vod_id", lambda _login: "1234567890")
    plan = stream_rewind.resolve_pull_plan(
        platform="twitch",
        channel="xqc",
        live_url="https://twitch.tv/xqc",
    )
    assert plan.source == "twitch_vod"
    assert plan.rewind_url == "https://www.twitch.tv/videos/1234567890"
    assert plan.live_url == "https://twitch.tv/xqc"


def test_twitch_falls_back_to_live_without_vod(monkeypatch) -> None:
    monkeypatch.setattr(stream_rewind, "_twitch_recording_vod_id", lambda _login: None)
    plan = stream_rewind.resolve_pull_plan(
        platform="twitch",
        channel="xqc",
        live_url="https://twitch.tv/xqc",
    )
    assert plan.source == "live"
    assert plan.rewind_url is None
    assert plan.live_url == "https://twitch.tv/xqc"


def test_youtube_uses_watch_url_when_live_id_found(monkeypatch) -> None:
    monkeypatch.setattr(stream_rewind, "_youtube_live_video_id", lambda _ch: "abcdefghijk")
    plan = stream_rewind.resolve_pull_plan(
        platform="youtube",
        channel="MyChan",
        live_url="https://www.youtube.com/@MyChan/live",
    )
    assert plan.source == "youtube_video"
    assert plan.rewind_url == "https://www.youtube.com/watch?v=abcdefghijk"


def test_kick_and_tiktok_stay_on_live(monkeypatch) -> None:
    plan = stream_rewind.resolve_pull_plan(
        platform="kick",
        channel="nick",
        live_url="https://kick.com/nick",
    )
    assert plan.rewind_url is None
    assert plan.source == "live"
    tiktok = stream_rewind.resolve_pull_plan(
        platform="tiktok",
        channel="creator",
        live_url="https://www.tiktok.com/@creator/live",
    )
    assert tiktok.rewind_url is None
