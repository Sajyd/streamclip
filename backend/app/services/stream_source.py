"""Resolve a live name or URL into a Streamlink target.

Supported platforms (built into Streamlink ≥ 6.8): Twitch, YouTube, Kick, TikTok.
Chat scoring still uses Twitch IRC when the platform is Twitch; other platforms
rely on speech and loudness from the pulled video.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlparse

PLATFORMS = frozenset({"twitch", "youtube", "kick", "tiktok"})
DEFAULT_PLATFORM = "twitch"

# Handles after @/# strip. Permissive across platforms; Streamlink validates live.
_HANDLE = re.compile(r"^[a-zA-Z0-9._-]{2,64}$")
_TWITCH = re.compile(r"^[a-z0-9_]{3,25}$")

_HOST_PLATFORM = {
    "twitch.tv": "twitch",
    "www.twitch.tv": "twitch",
    "m.twitch.tv": "twitch",
    "kick.com": "kick",
    "www.kick.com": "kick",
    "tiktok.com": "tiktok",
    "www.tiktok.com": "tiktok",
    "vm.tiktok.com": "tiktok",
    "youtube.com": "youtube",
    "www.youtube.com": "youtube",
    "m.youtube.com": "youtube",
    "youtu.be": "youtube",
}


@dataclass(frozen=True)
class LiveTarget:
    platform: str
    channel: str
    stream_url: str


def clean_handle(raw: str) -> str:
    text = unquote((raw or "").strip())
    text = text.lstrip("#@")
    # Bare "live" suffix from pasted paths like "name/live"
    if text.lower().endswith("/live"):
        text = text[: -len("/live")]
    return text.strip().strip("/")


def channel_ok(platform: str, channel: str) -> bool:
    if not channel or not _HANDLE.fullmatch(channel):
        return False
    if platform == "twitch":
        return bool(_TWITCH.fullmatch(channel.lower()))
    return True


def streamlink_url(platform: str, channel: str) -> str:
    """Canonical URL Streamlink plugins accept for a live channel."""
    if platform == "twitch":
        return f"https://twitch.tv/{channel.lower()}"
    if platform == "kick":
        return f"https://kick.com/{channel}"
    if platform == "tiktok":
        return f"https://www.tiktok.com/@{channel}/live"
    if platform == "youtube":
        # @handle live page; also works when the user pasted a video/channel URL
        # that we already normalized into a handle or UC id.
        if channel.startswith("UC") and len(channel) >= 20:
            return f"https://www.youtube.com/channel/{channel}/live"
        return f"https://www.youtube.com/@{channel}/live"
    raise ValueError(f"unsupported platform: {platform}")


def parse_live_input(raw: str, platform_hint: str | None = None) -> LiveTarget | None:
    """Turn a handle or URL into a Streamlink target.

    Returns None when the input is empty or cannot be understood.
    """
    text = (raw or "").strip()
    if not text:
        return None

    hint = platform_hint if platform_hint in PLATFORMS else None
    if "://" not in text and not text.lower().startswith(
        ("twitch.tv/", "www.twitch.tv/", "kick.com/", "www.kick.com/", "tiktok.com/", "www.tiktok.com/", "youtube.com/", "www.youtube.com/", "youtu.be/")
    ):
        platform = hint or DEFAULT_PLATFORM
        channel = clean_handle(text)
        if platform == "twitch":
            channel = channel.lower()
        if not channel_ok(platform, channel):
            return None
        return LiveTarget(platform=platform, channel=channel, stream_url=streamlink_url(platform, channel))

    url_text = text if "://" in text else f"https://{text}"
    parsed = urlparse(url_text)
    host = (parsed.hostname or "").lower()
    platform = _HOST_PLATFORM.get(host)
    if platform is None:
        return None

    path = unquote(parsed.path or "").strip("/")
    parts = [p for p in path.split("/") if p]
    channel = ""

    if platform == "twitch":
        channel = clean_handle(parts[0] if parts else "").lower()
    elif platform == "kick":
        # kick.com/{slug} — ignore video/clip paths for live ingest
        if parts and parts[0] not in {"video", "clip", "categories"}:
            channel = clean_handle(parts[0])
    elif platform == "tiktok":
        for part in parts:
            if part.startswith("@"):
                channel = clean_handle(part)
                break
            if part not in {"live", "video", "t"}:
                channel = clean_handle(part)
                break
    elif platform == "youtube":
        if host == "youtu.be" and parts:
            # Short links are VODs — Streamlink live needs a channel; reject.
            return None
        if parts:
            if parts[0] == "channel" and len(parts) >= 2:
                channel = parts[1]
            elif parts[0] == "c" and len(parts) >= 2:
                channel = clean_handle(parts[1])
            elif parts[0] == "user" and len(parts) >= 2:
                channel = clean_handle(parts[1])
            elif parts[0].startswith("@"):
                channel = clean_handle(parts[0])
            elif parts[0] == "live" and len(parts) >= 2:
                channel = clean_handle(parts[1])
            elif parts[0] not in {"watch", "embed", "shorts", "live"}:
                channel = clean_handle(parts[0])

    if hint and hint != platform:
        # Explicit platform from the form wins only when the URL had no host match;
        # here the URL already named a platform — keep it.
        pass

    if not channel_ok(platform, channel):
        return None
    return LiveTarget(platform=platform, channel=channel, stream_url=streamlink_url(platform, channel))


def normalize_slot(
    *,
    mode: str,
    channel: str,
    platform: str | None = None,
) -> dict[str, str] | None:
    """Validate one ingest slot. None means empty/invalid channel."""
    mode = mode if mode in ("rtmp", "watch") else "watch"
    hint = platform if platform in PLATFORMS else DEFAULT_PLATFORM
    target = parse_live_input(channel, hint)
    if target is None:
        return None
    return {
        "mode": mode,
        "platform": target.platform,
        "channel": target.channel,
        "stream_url": target.stream_url,
        "channel_error": "",
        "chat_error": "",
    }


def empty_slot(mode: str = "watch") -> dict[str, str]:
    return {
        "mode": mode if mode in ("rtmp", "watch") else "watch",
        "platform": DEFAULT_PLATFORM,
        "channel": "",
        "stream_url": "",
        "channel_error": "",
        "chat_error": "",
    }


def slot_stream_url(slot: dict[str, Any] | None) -> str:
    data = slot or {}
    url = str(data.get("stream_url") or "").strip()
    if url:
        return url
    platform = str(data.get("platform") or DEFAULT_PLATFORM)
    channel = str(data.get("channel") or "")
    if not channel:
        return ""
    try:
        return streamlink_url(platform if platform in PLATFORMS else DEFAULT_PLATFORM, channel)
    except ValueError:
        return ""
