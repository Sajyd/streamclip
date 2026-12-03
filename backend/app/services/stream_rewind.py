"""Resolve a from-the-beginning pull URL when the platform exposes one.

Twitch: public GQL ``stream.archiveVideo`` (growing VOD while live).
YouTube: live broadcast video id when Innertube exposes it (DVR from 0).
Kick / TikTok: no reliable full-start archive via Streamlink — live URL only.

The spot pulls ``rewind_url`` from t=0 when set, then hands off to ``live_url``.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from app.services.stream_source import streamlink_url

_TWITCH_CLIENT = "kimne78kx3ncx6brgo4mv6wki5h1ko"
_TWITCH_GQL = "https://gql.twitch.tv/gql"
_YT_PLAYER = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
_YT_CLIENT = {
    "clientName": "WEB",
    "clientVersion": "2.20240101.00.00",
}


@dataclass(frozen=True)
class PullPlan:
    """Where Streamlink should start, and where to continue once caught up."""

    live_url: str
    rewind_url: str | None
    source: str  # live | twitch_vod | youtube_video


def resolve_pull_plan(
    *,
    platform: str,
    channel: str,
    live_url: str = "",
) -> PullPlan:
    live = (live_url or "").strip() or _safe_live(platform, channel)
    if not live:
        return PullPlan(live_url="", rewind_url=None, source="live")

    rewind: str | None = None
    source = "live"
    if platform == "twitch":
        vod = _twitch_recording_vod_id(channel)
        if vod:
            rewind = f"https://www.twitch.tv/videos/{vod}"
            source = "twitch_vod"
    elif platform == "youtube":
        video_id = _youtube_live_video_id(channel)
        if video_id:
            rewind = f"https://www.youtube.com/watch?v={video_id}"
            source = "youtube_video"

    if rewind and rewind.rstrip("/") == live.rstrip("/"):
        rewind = None
        source = "live"
    return PullPlan(live_url=live, rewind_url=rewind, source=source)


def _safe_live(platform: str, channel: str) -> str:
    try:
        return streamlink_url(platform, channel)
    except ValueError:
        return ""


def _twitch_recording_vod_id(login: str) -> str | None:
    """Return the growing archive VOD id while the channel is live, else None."""
    login = (login or "").strip().lstrip("#@").lower()
    if not re.fullmatch(r"[a-z0-9_]{3,25}", login):
        return None
    body = json.dumps(
        {
            "query": (
                "query($login:String!){"
                "user(login:$login){"
                "stream{id archiveVideo{id}}"
                "videos(first:5,type:ARCHIVE,sort:TIME){edges{node{id status}}}"
                "}}"
            ),
            "variables": {"login": login},
        }
    ).encode()
    request = urllib.request.Request(
        _TWITCH_GQL,
        data=body,
        headers={"Client-ID": _TWITCH_CLIENT, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None
    user = (payload.get("data") or {}).get("user") if isinstance(payload, dict) else None
    if not isinstance(user, dict):
        return None
    stream = user.get("stream")
    if not isinstance(stream, dict):
        return None
    archive = stream.get("archiveVideo")
    if isinstance(archive, dict) and archive.get("id"):
        return str(archive["id"])
    edges = ((user.get("videos") or {}).get("edges")) if isinstance(user.get("videos"), dict) else None
    if isinstance(edges, list):
        for edge in edges:
            node = edge.get("node") if isinstance(edge, dict) else None
            if isinstance(node, dict) and node.get("status") == "RECORDING" and node.get("id"):
                return str(node["id"])
    return None


def _youtube_live_video_id(channel: str) -> str | None:
    """Best-effort live video id for @handle / UC… so Streamlink can open watch?v=."""
    channel = (channel or "").strip().lstrip("@")
    if not channel:
        return None
    if channel.startswith("UC") and len(channel) >= 20:
        live_page = f"https://www.youtube.com/channel/{channel}/live"
    else:
        live_page = f"https://www.youtube.com/@{channel}/live"
    request = urllib.request.Request(
        live_page,
        headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            html = response.read().decode("utf-8", "replace")
            final = response.geturl()
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    match = re.search(r"[?&]v=([a-zA-Z0-9_-]{11})", final)
    if match:
        return match.group(1)
    match = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)
    if match:
        return match.group(1)
    # Confirm the id is actually the live broadcast when possible.
    match = re.search(
        r'"videoDetails":\{[^}]*"videoId":"([a-zA-Z0-9_-]{11})"[^}]*"isLive(?:Content)?":true',
        html,
    )
    if match:
        return match.group(1)
    _ = _YT_PLAYER, _YT_CLIENT  # reserved if we later POST innertube
    return None
