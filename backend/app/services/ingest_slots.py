"""Per-live source: RTMP or streamlink, plus the Twitch login used for chat.

A plan stores one slot per simultaneous live. Slot 0 is the first server.
The next live uses the next slot, so two lives mean two channel names and
two video sources. The analysis (chat, speech, loudness) is the same on each.
"""

from __future__ import annotations

import re
from typing import Any

SLOT_CAP = 5
_LOGIN = re.compile(r"[a-z0-9_]{3,25}")


def clean_channel(raw: str) -> str:
    return raw.strip().lstrip("#@").lower()


def channel_ok(login: str) -> bool:
    return bool(_LOGIN.fullmatch(login))


def read_slots(profile: dict[str, Any] | None) -> list[dict[str, str]]:
    """Saved slots, or the older single channel if that is all we have."""
    data = profile or {}
    raw = data.get("ingest_slots")
    slots: list[dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw[:SLOT_CAP]:
            if not isinstance(item, dict):
                continue
            mode = item.get("mode") if item.get("mode") in ("rtmp", "watch") else "rtmp"
            slots.append(
                {
                    "mode": mode,
                    "channel": str(item.get("channel") or ""),
                    "channel_error": str(item.get("channel_error") or ""),
                    "chat_error": str(item.get("chat_error") or ""),
                }
            )
    if slots:
        return slots
    legacy = str(data.get("twitch_channel") or "")
    if legacy or data.get("ingest_mode") in ("rtmp", "watch"):
        mode = data.get("ingest_mode") if data.get("ingest_mode") in ("rtmp", "watch") else "rtmp"
        return [{"mode": mode, "channel": legacy, "channel_error": "", "chat_error": ""}]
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
        return {"mode": "rtmp", "channel": "", "channel_error": "", "chat_error": ""}
    if index < 0:
        index = 0
    if index >= len(slots):
        return slots[-1]
    return slots[index]


def pad_slots(slots: list[dict[str, str]], count: int) -> list[dict[str, str]]:
    """Always show one row per live the plan allows."""
    count = max(1, min(SLOT_CAP, count))
    out = [dict(item) for item in slots[:count]]
    while len(out) < count:
        out.append({"mode": "rtmp", "channel": "", "channel_error": "", "chat_error": ""})
    return out
