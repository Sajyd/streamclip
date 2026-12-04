"""Turn chat and loudness peaks into highlight moments. Runs on the API, not the spot.

Every detection path (Luna, audio, chat, quiet video) must leave the same complete
payload: word timings, streamer-camera box, title/hashtags, and start/end.
"""

from __future__ import annotations

from typing import Any

# Highlights are always a full minute. Shorter media must not create a moment.
MIN_MOMENT_MS = 60_000


def fit_moments_to_media(
    moments: list[dict[str, Any]], media_ms: int
) -> list[dict[str, Any]]:
    """Keep only full-minute windows that fit inside playable media.

    Media under 60s yields no moments — stretching past EOF freezes the last
    frame with silent audio.
    """
    if media_ms < MIN_MOMENT_MS:
        return []
    fitted: list[dict[str, Any]] = []
    for moment in moments:
        start = max(0, int(moment["start_ms"]))
        if start >= media_ms:
            continue
        end = min(int(moment["end_ms"]), media_ms)
        if end - start < MIN_MOMENT_MS:
            continue
        item = dict(moment)
        item["start_ms"] = start
        item["end_ms"] = end
        fitted.append(item)
    return fitted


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
    if duration_ms < MIN_MOMENT_MS:
        return moments
    span = duration_ms if duration_ms > 1_000 else min(max(frames, 1), 6) * 10_000
    end = min(span, MIN_MOMENT_MS)
    if end < MIN_MOMENT_MS:
        return moments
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
    """Merge post-Luna loudness/chat peaks onto moments.

    Title and description always prefer Luna when present. Chat spikes only
    boost existing Luna moments — never invent a clip for chat-on-fire on an
    AFK / empty stream. Audio spike-only windows remain a last-resort fallback.
    """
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
            existing = [str(item) for item in (moment.get("triggers") or [])]
            moment["triggers"] = sorted(set(existing + kinds))
            # Never replace a Luna title/description with a generic spike label.
            title = str(moment.get("title") or "").strip()
            if title:
                moment["title"] = title
            desc = str(moment.get("description") or "").strip()
            if desc:
                moment["description"] = desc
    for group in groups:
        at = int(group["time_ms"])
        if any(int(moment["start_ms"]) <= at <= int(moment["end_ms"]) for moment in moments):
            continue
        kinds = sorted(group["kinds"])
        # Chat-on-fire during AFK / empty / static streams must not invent clips.
        # Chat may only boost an existing Luna moment that already has visuals.
        if kinds == ["chat"]:
            continue
        if duration_ms < MIN_MOMENT_MS:
            continue
        start = max(0, at - 30_000)
        end = min(duration_ms, start + MIN_MOMENT_MS)
        start = max(0, end - MIN_MOMENT_MS)
        if end - start < MIN_MOMENT_MS:
            continue
        quote = _words_in_range(words, start, end)
        # Fallback only — on-box should already have asked Luna for copy.
        title = " ".join(str(word["text"]) for word in quote[:8])[:80]
        if not title:
            title = "Bruit fort détecté" if "audio" in kinds else "Chat"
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


def enrich_moments(
    moments: list[dict[str, Any]],
    words: list[dict[str, Any]],
    *,
    camera: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Fill every moment with ASR words, shared camera, and hashtags.

    Detection by audio/chat/video must not drop caption timings or the streamer
    cam box that Luna (or a prior moment) already found on the same segment.
    """
    shared = _best_camera(moments, camera)
    for moment in moments:
        start = int(moment["start_ms"])
        end = int(moment["end_ms"])
        # Only FastWhisper timings — never keep Luna-invented words.
        moment["words"] = _words_in_range(words, start, end)
        moment["camera"] = dict(shared)
        _ensure_hashtags(moment)
    return moments


def _words_in_range(
    words: list[dict[str, Any]], start_ms: int, end_ms: int
) -> list[dict[str, Any]]:
    return [
        word
        for word in words
        if int(word["end_ms"]) >= start_ms and int(word["start_ms"]) <= end_ms
    ]


# Luna often copies schema-example coords instead of measuring the webcam.
# These sentinels are (or were) in the prompt samples — treat as undetected.
_CAMERA_PROMPT_ECHO = frozenset(
    {
        (1, 1),  # current packed-prompt placeholder
        (1400, 480),  # previous packed / full-prompt sample (mid-right gameplay)
    }
)


def _parse_camera(raw: dict[str, Any] | None) -> dict[str, Any]:
    cam = raw or {}
    x = max(0, min(1919, int(cam.get("x") or 960)))
    y = max(0, min(1079, int(cam.get("y") or 200)))
    detected = bool(cam.get("detected"))
    if detected and (x, y) in _CAMERA_PROMPT_ECHO:
        detected = False
        x, y = 960, 200
    return {"detected": detected, "x": x, "y": y}


def _best_camera(
    moments: list[dict[str, Any]], fallback: dict[str, Any] | None
) -> dict[str, Any]:
    """Prefer an already-detected cam on any moment, else the segment-level box."""
    for moment in moments:
        cam = _parse_camera(moment.get("camera") if isinstance(moment.get("camera"), dict) else {})
        if cam["detected"]:
            return cam
    parsed = _parse_camera(fallback if isinstance(fallback, dict) else {})
    if parsed["detected"]:
        return parsed
    return parsed


def _ensure_hashtags(moment: dict[str, Any]) -> None:
    tags = [str(tag) for tag in (moment.get("hashtags") or []) if str(tag).strip()][:12]
    if not tags:
        triggers = [str(item) for item in (moment.get("triggers") or [])]
        tags = ["#highlight", "#live"]
        if "audio" in triggers:
            tags.append("#reaction")
        if "chat" in triggers:
            tags.append("#viral")
        if "video" in triggers:
            tags.append("#clip")
    moment["hashtags"] = tags
    desc = str(moment.get("description") or "").strip()
    if tags and not any(tag in desc for tag in tags):
        desc = (desc + " " + " ".join(tags)).strip()
    moment["description"] = desc[:2000]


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
