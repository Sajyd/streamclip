"""Per-live source: Streamlink (default) or RTMP, plus the channel used for chat.

A plan stores one slot per simultaneous live. Slot 0 is the first server.
The next live uses the next slot, so two lives mean two channel names and
two video sources. Analysis (speech, loudness; Twitch chat when applicable)
is the same shape on each.
"""

from __future__ import annotations

from typing import Any

from app.services.stream_source import (
    DEFAULT_PLATFORM,
    PLATFORMS,
    channel_ok,
    clean_handle,
    empty_slot,
    slot_stream_url,
)

SLOT_CAP = 5
PUBLISH_PLATFORMS = ("youtube", "tiktok", "instagram")

# Re-export for callers that imported these from here.
__all__ = [
    "SLOT_CAP",
    "channel_ok",
    "clean_channel",
    "empty_slot",
    "pad_slots",
    "pick_slot",
    "read_slots",
    "slot_from_path",
    "slot_stream_url",
]


def clean_channel(raw: str) -> str:
    return clean_handle(raw).lower()


def parse_auto_publish(raw: object) -> list[str]:
    """Platforms chosen for one live. Unknown names are dropped."""
    parts = [str(item) for item in raw] if isinstance(raw, list) else str(raw or "").split(",")
    chosen: list[str] = []
    for part in parts:
        item = part.strip()
        if item in PUBLISH_PLATFORMS and item not in chosen:
            chosen.append(item)
    return chosen


def format_auto_publish(raw: object) -> str:
    return ",".join(parse_auto_publish(raw))


def effective_platforms(profile: dict[str, Any] | None, slot_index: int) -> list[str]:
    """Platforms armed for this live. A slot choice wins; otherwise the org default."""
    data = profile or {}
    slots = read_slots(data)
    if 0 <= slot_index < len(slots) and "auto_publish" in slots[slot_index]:
        return parse_auto_publish(slots[slot_index].get("auto_publish"))
    return parse_auto_publish(data.get("auto_publish_platforms"))


def carry_auto_publish(
    previous: list[dict[str, str]], index: int, normalized: dict[str, str]
) -> str | None:
    """Keep a live's publish choice when its URL is saved again."""

    def ident(slot: dict[str, str]) -> tuple[str, str, str]:
        return (slot.get("mode", ""), slot.get("platform", ""), slot.get("channel", ""))

    target = ident(normalized)
    matches = [slot for slot in previous if ident(slot) == target and "auto_publish" in slot]
    if len(matches) == 1:
        return str(matches[0]["auto_publish"])
    if (
        0 <= index < len(previous)
        and ident(previous[index]) == target
        and "auto_publish" in previous[index]
    ):
        return str(previous[index]["auto_publish"])
    if matches:
        return str(matches[0]["auto_publish"])
    return None


def read_slots(profile: dict[str, Any] | None) -> list[dict[str, str]]:
    """Saved slots, or the older single channel if that is all we have."""
    data = profile or {}
    raw = data.get("ingest_slots")
    slots: list[dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw[:SLOT_CAP]:
            if not isinstance(item, dict):
                continue
            raw_mode = item.get("mode")
            mode = raw_mode if raw_mode in ("rtmp", "watch") else "watch"
            raw_platform = item.get("platform")
            platform = raw_platform if raw_platform in PLATFORMS else DEFAULT_PLATFORM
            channel = str(item.get("channel") or "")
            stream_url = str(item.get("stream_url") or "") or slot_stream_url(
                {"platform": platform, "channel": channel}
            )
            saved: dict[str, str] = {
                "mode": str(mode),
                "platform": str(platform),
                "channel": channel,
                "stream_url": stream_url,
                "channel_error": str(item.get("channel_error") or ""),
                "chat_error": str(item.get("chat_error") or ""),
            }
            if "auto_publish" in item:
                saved["auto_publish"] = format_auto_publish(item.get("auto_publish"))
            slots.append(saved)
    if slots:
        return slots
    legacy = str(data.get("twitch_channel") or "")
    if legacy or data.get("ingest_mode") in ("rtmp", "watch"):
        raw_mode = data.get("ingest_mode")
        mode = str(raw_mode) if raw_mode in ("rtmp", "watch") else "watch"
        raw_platform = data.get("ingest_platform")
        platform = str(raw_platform) if raw_platform in PLATFORMS else DEFAULT_PLATFORM
        return [
            {
                "mode": mode,
                "platform": platform,
                "channel": legacy,
                "stream_url": slot_stream_url({"platform": platform, "channel": legacy}),
                "channel_error": "",
                "chat_error": "",
            }
        ]
    return []


def slot_from_path(path: str) -> int:
    """RTMP path slot. `live/{id}/{key}` is live 0; `.../{key}/1` is the next one."""
    parts = [part for part in path.strip("/").split("/") if part]
    if len(parts) >= 2 and parts[-1].isdigit() and not parts[-1].startswith("sc_"):
        return max(0, min(SLOT_CAP - 1, int(parts[-1])))
    return 0


def pick_slot(profile: dict[str, Any] | None, index: int) -> dict[str, str]:
    slots = read_slots(profile)
    if not slots:
        return empty_slot("watch")
    if index < 0:
        index = 0
    if index >= len(slots):
        return slots[-1]
    return slots[index]


def pad_slots(slots: list[dict[str, str]], count: int) -> list[dict[str, str]]:
    """Pad or trim to ``count`` configured lives (1..SLOT_CAP)."""
    count = max(1, min(SLOT_CAP, count))
    out = [dict(item) for item in slots[:count]]
    while len(out) < count:
        out.append(empty_slot("watch"))
    return out
