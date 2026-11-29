"""Turn chat and loudness peaks into highlight moments. Runs on the API, not the spot."""

from __future__ import annotations

from typing import Any


def keep_visible_video(
    moments: list[dict[str, Any]],
    *,
    frames: int,
    words: list[dict[str, Any]],
    spikes: list[dict[str, Any]],
    duration_ms: int,
) -> list[dict[str, Any]]:
    """A picture with no speech and no chat is still one clip.

    Luna is told to return nothing when it cannot find a reaction. A quiet
    background video then disappears. Keep the first minute of that picture.
    """
    if moments or frames <= 0 or words:
        return moments
    if any(str(item.get("kind") or "") == "chat" for item in spikes):
        return moments
    span = duration_ms if duration_ms > 1_000 else min(max(frames, 1), 6) * 10_000
    end = min(span, 60_000)
    return [
        {
            "start_ms": 0,
            "end_ms": end,
            "score": 0.4,
            "title": "Extrait",
            "description": "Vidéo sans message de chat ni voix détectée.",
            "hashtags": [],
            "category": "reaction",
            "words": [],
            "camera": {"detected": False, "x": 960, "y": 200},
            "triggers": ["video"],
        }
    ]


def fuse_moments(
    moments: list[dict[str, Any]],
    spikes: list[dict[str, Any]],
    words: list[dict[str, Any]],
    duration_ms: int,
) -> list[dict[str, Any]]:
    """A peak becomes a moment only when the transcript shows someone spoke."""
    groups: list[dict[str, Any]] = []
    for spike in sorted(spikes, key=lambda item: int(item["time_ms"])):
        kind = str(spike.get("kind") or "")
        if kind not in ("chat", "audio"):
            continue
        at = int(spike["time_ms"])
        if groups and at - int(groups[-1]["time_ms"]) <= 15_000:
            groups[-1]["kinds"].add(kind)
        else:
            groups.append({"time_ms": at, "kinds": {kind}})
    for moment in moments:
        kinds = sorted(
            {
                kind
                for group in groups
                if int(moment["start_ms"]) <= int(group["time_ms"]) <= int(moment["end_ms"])
                for kind in group["kinds"]
            }
        )
        if kinds:
            moment["score"] = round(min(1.0, float(moment["score"]) + 0.05 * len(kinds)), 3)
            moment["triggers"] = kinds
    for group in groups:
        at = int(group["time_ms"])
        if any(int(moment["start_ms"]) <= at <= int(moment["end_ms"]) for moment in moments):
            continue
        start = max(0, at - 30_000)
        end = min(duration_ms, start + 60_000)
        start = max(0, end - 60_000)
        quote = [
            word
            for word in words
            if int(word["end_ms"]) >= start and int(word["start_ms"]) <= end
        ]
        if len(quote) < 2 and (words or "audio" not in group["kinds"]):
            continue
        kinds = sorted(group["kinds"])
        title = " ".join(str(word["text"]) for word in quote[:8])[:80]
        if not title:
            title = "Cri" if "audio" in kinds else "Moment fort"
        moments.append(
            {
                "start_ms": start,
                "end_ms": max(start + 1, end),
                "score": 0.74 if len(kinds) > 1 else 0.58,
                "title": title,
                "description": "Repéré par " + " et ".join(kinds) + ".",
                "hashtags": [],
                "category": "reaction",
                "words": quote,
                "camera": {"detected": False, "x": 960, "y": 200},
                "triggers": kinds,
            }
        )
    return _dedupe(moments)


def _dedupe(moments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(moments, key=lambda item: (-float(item["score"]), int(item["start_ms"])))
    kept: list[dict[str, Any]] = []
    for moment in ordered:
        if any(
            not (
                int(moment["end_ms"]) <= int(other["start_ms"])
                or int(moment["start_ms"]) >= int(other["end_ms"])
            )
            for other in kept
        ):
            continue
        kept.append(moment)
    return sorted(kept, key=lambda item: int(item["start_ms"]))
