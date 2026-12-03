"""Lightweight “is this channel live?” checks — no EC2, no Streamlink.

Used by the cron and by paste/sync so we only boot a spot when the platform
says the stream is on air, and we tear it down when it goes offline.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from app.services.stream_source import PLATFORMS

_TWITCH_CLIENT = "kimne78kx3ncx6brgo4mv6wki5h1ko"
_TWITCH_GQL = "https://gql.twitch.tv/gql"
_UA = "Mozilla/5.0 (compatible; StreamclipProbe/1.0)"


def is_live(*, platform: str, channel: str, stream_url: str = "") -> bool | None:
    """True / False when known; None when the probe failed (do not act)."""
    platform = (platform or "").strip().lower()
    channel = (channel or "").strip().lstrip("@#")
    if platform not in PLATFORMS or not channel:
        return None
    try:
        if platform == "twitch":
            return _twitch_live(channel)
        if platform == "kick":
            return _kick_live(channel)
        if platform == "youtube":
            return _youtube_live(channel, stream_url)
        if platform == "tiktok":
            return _tiktok_live(channel)
    except Exception:  # noqa: BLE001 — probe must never break the cron
        return None
    return None


def _get(url: str, *, timeout: float = 8.0, headers: dict[str, str] | None = None) -> tuple[str, str]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": _UA, "Accept-Language": "en", **(headers or {})},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", "replace")
        return body, response.geturl()


def _twitch_live(login: str) -> bool | None:
    login = login.lower()
    if not re.fullmatch(r"[a-z0-9_]{3,25}", login):
        return False
    body = json.dumps(
        {
            "query": "query($login:String!){user(login:$login){stream{id type}}}",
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
        return False
    stream = user.get("stream")
    return isinstance(stream, dict) and bool(stream.get("id"))


def _kick_live(slug: str) -> bool | None:
    url = f"https://kick.com/api/v2/channels/{urllib.parse.quote(slug)}"
    try:
        raw, _ = _get(url, headers={"Accept": "application/json"})
        payload = json.loads(raw)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None
    if not isinstance(payload, dict):
        return None
    live = payload.get("livestream")
    if live is None:
        return False
    if isinstance(live, dict):
        return bool(live.get("id") or live.get("session_title") or live.get("is_live"))
    return bool(live)


def _youtube_live(channel: str, stream_url: str) -> bool | None:
    channel = channel.lstrip("@")
    if channel.startswith("UC") and len(channel) >= 20:
        page = f"https://www.youtube.com/channel/{channel}/live"
    else:
        page = f"https://www.youtube.com/@{channel}/live"
    if "youtube.com" in (stream_url or "") and "/live" in stream_url:
        page = stream_url.strip()
    try:
        html, final = _get(page)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    if re.search(r'"isLive(?:Content)?":\s*true', html):
        return True
    if re.search(r"[?&]v=([a-zA-Z0-9_-]{11})", final) and "/live" in page:
        # /live redirected to a watch URL usually means an active broadcast.
        return True
    if '"isLive":false' in html or '"isLiveContent":false' in html:
        return False
    # Offline /live often lands on the channel home without a video id.
    if "/@" in final and "/live" not in final and "watch" not in final:
        return False
    return False


def _tiktok_live(handle: str) -> bool | None:
    handle = handle.lstrip("@")
    page = f"https://www.tiktok.com/@{handle}/live"
    try:
        html, final = _get(page)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    if "LiveRoom" in html or '"status":2' in html or "isLive\":true" in html:
        return True
    if "/live" in final and ("status\":4" in html or "finished" in html.lower()):
        return False
    # Many offline handles still 200 on /live with empty room — treat as offline.
    if "roomId" not in html and "room_id" not in html:
        return False
    return False
