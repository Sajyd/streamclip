#!/usr/bin/env python3
"""On-box 5-min segment analysis for the dedicated :8080 agent.

Runs on the EC2 spot with stdlib + boto3 (installed at boot):
  keyframes at fixed times → shared Whisper spot (word times) → Bedrock GPT-6 Luna →
  POST moments to the API persist hook.

Deployed as /usr/local/bin/streamclip_onbox_analyze.py alongside the agent.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from array import array
from pathlib import Path
from statistics import median
from typing import Any

# One still every 10s (≤24 per 5-min window). Keyframe-only so the decoder
# does not fight the RTMP reader on a 2 vCPU box.
FRAME_EVERY_SEC = 10
MAX_FRAMES = 30
EXTRACT_TIMEOUT_S = 20
MIN_MOMENT_MS = 30_000
MAX_MOMENT_MS = 60_000
TARGET_MOMENT_MS = 60_000
DEFAULT_MODEL = "global.openai.gpt-6-luna"
DEFAULT_BEDROCK_REGION = "eu-north-1"

SYSTEM_PROMPT = """Tu analyses un extrait de live de 5 minutes (images + transcription).
Repère les moments viraux pour Shorts/TikTok/Reels.

Règles strictes:
- Chaque moment dure entre 30 et 60 secondes (préfère 60).
- Les moments ne se chevauchent pas.
- start_ms et end_ms sont relatifs au début de cet extrait, en millisecondes.
- Le JSON words donne start_ms/end_ms de chaque mot. Le JSON frames donne time_ms de chaque image.
- words.start_ms et frames.time_ms partagent la même horloge (ms depuis le début de l'extrait).
- Place le moment sur les mots parlés qui tombent sur ces images.
- Pour CHAQUE signal audio/chat fourni, tu DOIS produire un moment qui couvre ce time_ms,
  avec titre accrocheur + description (même si la réaction est surtout sonore ou chat).
- S'il n'y a ni réaction claire ni signal: moments: [].
- Score de viralité entre 0 et 1.
- Titre accrocheur + description avec hashtags.
- TOUJOURS renseigner la webcam streamer au niveau racine (même si moments est vide).
  Cherche le petit cadre facecam (souvent coin haut-droit ou haut-gauche). Si visible,
  camera.detected=true et (x,y)=centre sur un cadre 1920x1080. Sinon detected=false.
- Réponds UNIQUEMENT en JSON valide, schéma:
{
  "camera": {"detected": true, "x": 1600, "y": 220},
  "moments": [
    {
      "start_ms": 0,
      "end_ms": 60000,
      "score": 0.8,
      "title": "...",
      "description": "... #tag",
      "hashtags": ["#tag"],
      "category": "punchline",
      "words": [{"text":"mot","start_ms":0,"end_ms":200}],
      "camera": {"detected": true, "x": 1600, "y": 220}
    }
  ]
}
Si aucun moment viral: {"camera": {"detected": false, "x": 960, "y": 200}, "moments": []}.
"""


def _log(msg: str) -> None:
    line = f"{__import__('time').strftime('%Y-%m-%dT%H:%M:%SZ', __import__('time').gmtime())} {msg}\n"
    try:
        with Path("/var/log/streamclip-analyze.log").open("a") as fh:
            fh.write(line)
    except OSError:
        pass


def _ffmpeg() -> str:
    for candidate in (
        shutil.which("ffmpeg"),
        "/usr/local/bin/ffmpeg",
        "/usr/bin/ffmpeg",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("ffmpeg not found")


def probe_duration_ms(video: Path) -> int | None:
    """Actual media duration for quota — not wall-clock of the recorder."""
    probe = next(
        (
            p
            for p in (shutil.which("ffprobe"), "/usr/local/bin/ffprobe", "/usr/bin/ffprobe")
            if p and Path(p).is_file()
        ),
        None,
    )
    if not probe or not video.is_file():
        return None
    try:
        out = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, check=False, timeout=10,
        )
        sec = float((out.stdout or "").strip())
        if out.returncode == 0 and math.isfinite(sec) and sec > 0:
            return max(1, int(sec * 1000))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    return None


def _run_ffmpeg(cmd: list[str], *, timeout: int) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, check=False, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        _log(f"ffmpeg_timeout timeout={timeout}s")
        return None


def extract_frames(video: Path, out_dir: Path) -> list[tuple[Path, int]]:
    """One JPEG at 0s, 10s, 20s, … on the finished segment file.

    Each still is sought on its own. A finished MP4 is not the live RTMP read,
    so this does not stall the recorder. The timestamp is the position asked
    for, in milliseconds from the start of the segment.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    if not video.is_file() or video.stat().st_size < 10_000:
        return []
    ff = _ffmpeg()
    found: list[tuple[Path, int]] = []
    for index in range(MAX_FRAMES):
        time_ms = index * FRAME_EVERY_SEC * 1000
        dest = out_dir / f"t{time_ms:07d}.jpg"
        grab = [
            ff,
            "-y",
            "-threads",
            "1",
            "-ss",
            f"{time_ms / 1000:.3f}",
            "-i",
            str(video),
            "-an",
            "-frames:v",
            "1",
            "-vf",
            "scale=-2:360",
            "-q:v",
            "8",
            str(dest),
        ]
        _run_ffmpeg(grab, timeout=EXTRACT_TIMEOUT_S)
        if not dest.is_file() or dest.stat().st_size <= 500:
            break
        found.append((dest, time_ms))
    _log(
        "extract_frames_ok "
        f"count={len(found)} every_s={FRAME_EVERY_SEC} "
        f"times={[time_ms for _, time_ms in found]}"
    )
    return found


def extract_audio_wav(video: Path, wav: Path) -> bool:
    """Force a 16 kHz mono PCM WAV, including fragmented MP4."""
    if not video.is_file() or video.stat().st_size < 1000:
        _log("extract_audio_fail missing")
        return False
    ff = _ffmpeg()
    head = [
        ff, "-y", "-nostdin", "-loglevel", "error", "-fflags", "+genpts+discardcorrupt",
        "-err_detect", "ignore_err", "-analyzeduration", "10000000", "-probesize", "10000000",
        "-i", str(video),
    ]
    tail = ["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", str(wav)]
    for audio_map in ("0:a:0", "0:a?", ""):
        wav.unlink(missing_ok=True)
        cmd = head + (["-map", audio_map] if audio_map else []) + tail
        proc = _run_ffmpeg(cmd, timeout=120)
        if proc and proc.returncode == 0 and wav.is_file() and wav.stat().st_size > 1000:
            _log(f"extract_audio_ok bytes={wav.stat().st_size}")
            return True
    _log("extract_audio_fail")
    return False


def _words_from_spot(payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """Whisper spot JSON. Times are already milliseconds from the segment start."""
    words: list[dict[str, Any]] = []
    for word in payload.get("words") or []:
        text = str(word.get("text") or "").strip()
        if not text:
            continue
        try:
            start_ms = int(word["start_ms"])
            end_ms = int(word["end_ms"])
        except (KeyError, TypeError, ValueError):
            continue
        words.append({"text": text, "start_ms": start_ms, "end_ms": max(start_ms + 1, end_ms)})
    text = str(payload.get("text") or "").strip() or " ".join(word["text"] for word in words)
    return text, words


def _asr_lookup_url() -> str:
    event = (os.environ.get("EVENT_URL") or "").strip().rstrip("/")
    if event.endswith("/event"):
        return event[: -len("/event")] + "/asr"
    return f"{event}/asr" if event else ""


def _asr_get(url: str, hook: str, timeout: int) -> dict[str, Any] | None:
    try:
        req = urllib.request.Request(  # noqa: S310
            url, headers={"X-Streamclip-Ingest-Secret": hook}
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            if getattr(resp, "status", 200) != 200:
                return None
            return json.loads(resp.read().decode() or "{}")
    except Exception as exc:  # noqa: BLE001
        _log(f"asr_wait err={exc}")
        return None


def transcribe(audio: bytes, storage_key: str = "") -> tuple[str, list[dict[str, Any]]]:
    """Post WAV to Whisper. Three starts, each waits until /health, then words."""
    _ = storage_key
    provider = (os.environ.get("ASR_PROVIDER") or "whisper").strip().lower()
    if provider in ("", "none") or not audio:
        _log(f"asr_skipped bytes={len(audio) if audio else 0}")
        return "", []
    lookup = _asr_lookup_url()
    hook = os.environ.get("HOOK") or ""
    if not lookup or not hook:
        _log("asr_skipped no_hook")
        return "", []
    payload: dict[str, Any] | None = None
    for attempt in range(1, 4):
        host = str((_asr_get(lookup, hook, 20) or {}).get("url") or "").rstrip("/")
        if not host:
            _log(f"asr_wait attempt={attempt} starting")
            time.sleep(5)
            continue
        ready = False
        for _poll in range(12):
            if _asr_get(host + "/health", hook, 5):
                ready = True
                break
            time.sleep(5)
        if not ready:
            _log(f"asr_wait attempt={attempt} unhealthy")
            continue
        try:
            req = urllib.request.Request(  # noqa: S310
                host + "/transcribe", data=audio, method="POST",
                headers={"Content-Type": "audio/wav", "X-Streamclip-Ingest-Secret": hook},
            )
            with urllib.request.urlopen(req, timeout=600) as resp:  # noqa: S310
                payload = json.loads(resp.read().decode() or "{}")
            break
        except urllib.error.HTTPError as exc:
            _log(f"asr_fail status={exc.code} attempt={attempt}")
            if exc.code in (400, 401):
                return "", []
        except Exception as exc:  # noqa: BLE001
            _log(f"asr_fail err={exc} attempt={attempt}")
    if not payload:
        _log("asr_skipped no_spot")
        return "", []
    text, words = _words_from_spot(payload)
    _log(f"asr_ok words={len(words)} chars={len(text)} text={_clip(text, 120)}")
    return text, words


def _parse_camera(raw: Any) -> dict[str, Any]:
    cam = raw if isinstance(raw, dict) else {}
    return {
        "detected": bool(cam.get("detected")),
        "x": max(0, min(1919, int(cam.get("x") or 960))),
        "y": max(0, min(1079, int(cam.get("y") or 200))),
    }


def _best_camera(
    moments: list[dict[str, Any]], segment_camera: dict[str, Any] | None
) -> dict[str, Any]:
    for moment in moments:
        cam = _parse_camera(moment.get("camera"))
        if cam["detected"]:
            return cam
    return _parse_camera(segment_camera)


def _clamp_moment(raw: dict[str, Any]) -> dict[str, Any] | None:
    try:
        start = int(raw["start_ms"])
        end = int(raw["end_ms"])
    except (KeyError, TypeError, ValueError):
        return None
    if end <= start:
        return None
    duration = end - start
    if duration < MIN_MOMENT_MS:
        end = start + MIN_MOMENT_MS
    if end - start > MAX_MOMENT_MS:
        end = start + TARGET_MOMENT_MS
    if MIN_MOMENT_MS <= (end - start) < TARGET_MOMENT_MS:
        end = min(start + TARGET_MOMENT_MS, 300_000)
    words = []
    for w in raw.get("words") or []:
        try:
            words.append(
                {
                    "text": str(w.get("text") or ""),
                    "start_ms": int(w["start_ms"]),
                    "end_ms": int(w["end_ms"]),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    hashtags = [str(h) for h in (raw.get("hashtags") or [])][:12]
    desc = str(raw.get("description") or "").strip()
    if hashtags and not any(h in desc for h in hashtags):
        desc = (desc + " " + " ".join(hashtags)).strip()
    return {
        "start_ms": max(0, start),
        "end_ms": min(300_000, end),
        "score": max(0.0, min(1.0, float(raw.get("score") or 0))),
        "title": str(raw.get("title") or "Moment fort")[:200],
        "description": desc[:2000],
        "hashtags": hashtags,
        "category": str(raw.get("category") or "punchline")[:32],
        "words": words,
        "camera": _parse_camera(raw.get("camera")),
    }


def _dedupe(moments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(moments, key=lambda m: (-float(m["score"]), int(m["start_ms"])))
    kept: list[dict[str, Any]] = []
    for moment in ordered:
        if any(
            not (
                int(moment["end_ms"]) <= int(k["start_ms"])
                or int(moment["start_ms"]) >= int(k["end_ms"])
            )
            for k in kept
        ):
            continue
        kept.append(moment)
    return sorted(kept, key=lambda m: int(m["start_ms"]))


def _parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    return json.loads(text)


def _clip(value: Any, limit: int) -> str:
    text = str(value or "").replace("\n", " ")
    return text[:limit]


def _converse_text(response: dict[str, Any]) -> str:
    parts = response.get("output", {}).get("message", {}).get("content", [])
    return " ".join(
        part.get("text", "") for part in parts if isinstance(part, dict) and "text" in part
    ).strip()


def _pcm(wav: bytes) -> bytes:
    if len(wav) < 44 or wav[:4] != b"RIFF":
        return b""
    i = 12
    while i + 8 <= len(wav):
        size = int.from_bytes(wav[i + 4 : i + 8], "little")
        if wav[i : i + 4] == b"data":
            return wav[i + 8 : i + 8 + size]
        i += 8 + size + (size & 1)
    return b""


def audio_spike_times(wav: bytes) -> list[int]:
    samples = array("h")
    pcm = _pcm(wav)
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    hop = 8000
    if len(samples) < hop * 4:
        return []
    levels = []
    for start in range(0, len(samples) - hop + 1, hop):
        window = samples[start : start + hop : 4]
        levels.append(math.sqrt(sum(s * s for s in window) / len(window)))
    base = max(median(levels), 50)
    hits, last = [], -10**9
    for i, level in enumerate(levels):
        at = i * 500
        if level >= 3 * base and at - last >= 8000:
            hits.append(at)
            last = at
    return hits


def chat_spike_times(stamps_ms: list[int], duration_ms: int) -> list[int]:
    if duration_ms < 60000:
        return []
    secs = min(int(duration_ms // 1000), 300)
    counts = [0] * (secs + 1)
    for raw in stamps_ms:
        try:
            sec = int(raw) // 1000
        except (TypeError, ValueError):
            continue
        if 0 <= sec <= secs:
            counts[sec] += 1
    hits: list[int] = []
    for end in range(60, secs + 1):
        recent = sum(counts[end - 9 : end + 1])
        base = sum(counts[: end - 9]) / max(end - 9, 1) * 10
        at = end * 1000
        if recent >= 40 and recent >= 3 * base and (not hits or at - hits[-1] >= 20000):
            hits.append(at)
    return hits


def _luna_timeline(
    transcript_text: str,
    transcript_words: list[dict[str, Any]],
    frames: list[tuple[Path, int]],
    signals: list[dict[str, Any]] | None = None,
) -> str:
    """JSON clock Luna uses to place a highlight inside the segment."""
    payload = {
        "clock": "ms_from_segment_start",
        "signals": [
            {"kind": str(item.get("kind") or ""), "time_ms": int(item["time_ms"])}
            for item in (signals or [])[:12]
            if "time_ms" in item
        ],
        "words": [
            {
                "text": str(word.get("text") or ""),
                "start_ms": int(word["start_ms"]),
                "end_ms": int(word["end_ms"]),
            }
            for word in transcript_words[:2000]
            if "start_ms" in word and "end_ms" in word
        ],
        "frames": [
            {"index": index + 1, "time_ms": time_ms} for index, (_, time_ms) in enumerate(frames)
        ],
        "transcript": transcript_text[:12000],
    }
    return json.dumps(payload, ensure_ascii=False)


def _luna_content(
    transcript_text: str,
    transcript_words: list[dict[str, Any]],
    frames: list[tuple[Path, int]],
    signals: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Timeline JSON, then each distinct JPEG labeled with its segment time.

    Repeating the same JPEG several times makes Bedrock bill 2 input tokens and
    ignore the transcript. Identical bytes are sent once; every timestamp stays
    in the JSON.
    """
    content: list[dict[str, Any]] = [
        {"text": _luna_timeline(transcript_text, transcript_words, frames, signals)}
    ]
    seen: set[bytes] = set()
    for _path, time_ms in frames:
        data = _path.read_bytes()
        if data in seen:
            continue
        seen.add(data)
        content.append({"text": f"frame at {time_ms} ms"})
        content.append({"image": {"format": "jpeg", "source": {"bytes": data}}})
    return content


def _bedrock_region(raw: str) -> str:
    """eu-north-1a, 1b and 1c are one Bedrock endpoint."""
    text = (raw or "").strip()
    if text.startswith("eu-north-1"):
        return "eu-north-1"
    return text or DEFAULT_BEDROCK_REGION


def _bedrock_model(model: str, region: str) -> str:
    if region == "eu-north-1" and model.startswith("us."):
        return "global." + model[3:]
    return model


def luna_analyze(
    *,
    transcript_text: str,
    transcript_words: list[dict[str, Any]],
    frames: list[tuple[Path, int]],
    signals: list[dict[str, Any]] | None = None,
    client: Any | None = None,
) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """Call Bedrock GPT-6 Luna. Returns (moments, model_id, diagnostics)."""
    region = _bedrock_region(os.environ.get("BEDROCK_REGION") or "")
    model = _bedrock_model(
        (os.environ.get("BEDROCK_MODEL") or DEFAULT_MODEL).strip(), region
    )
    diagnostics: dict[str, Any] = {
        "model": model,
        "region": region,
        "frames": len(frames),
        "transcript_chars": len(transcript_text),
        "word_count": len(transcript_words),
        "transcript_preview": _clip(transcript_text, 160),
        "camera": {"detected": False, "x": 960, "y": 200},
    }
    if client is None:
        try:
            import boto3  # type: ignore[import-untyped]
        except ImportError as exc:
            raise RuntimeError("boto3 required on dedicated box") from exc
        client = boto3.client("bedrock-runtime", region_name=region)
    content = _luna_content(transcript_text, transcript_words, frames, signals)
    response = client.converse(
        modelId=model,
        system=[{"text": SYSTEM_PROMPT}],
        messages=[{"role": "user", "content": content}],
        inferenceConfig={"maxTokens": 4096},
    )
    text = _converse_text(response)
    usage = response.get("usage") or {}
    diagnostics["stop_reason"] = response.get("stopReason")
    diagnostics["input_tokens"] = usage.get("inputTokens")
    diagnostics["output_tokens"] = usage.get("outputTokens")
    diagnostics["raw_preview"] = _clip(text, 400)
    try:
        payload = _parse_json(text)
    except json.JSONDecodeError:
        diagnostics["parse_ok"] = False
        diagnostics["empty_reason"] = "invalid_json"
        _log(f"luna_invalid_json preview={diagnostics['raw_preview'][:160]}")
        return [], model, diagnostics
    raw_items = payload.get("moments") or []
    if not isinstance(raw_items, list):
        raw_items = []
    diagnostics["parse_ok"] = True
    diagnostics["raw_moments"] = len(raw_items)
    segment_camera = _parse_camera(payload.get("camera"))
    moments: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            dropped.append({"reason": "not_object"})
            continue
        moment = _clamp_moment(item)
        if moment is None:
            dropped.append({"reason": "invalid_range"})
            continue
        moments.append(moment)
    kept = _dedupe(moments)
    camera = _best_camera(kept, segment_camera)
    for moment in kept:
        if not moment["camera"]["detected"] and camera["detected"]:
            moment["camera"] = dict(camera)
    diagnostics["camera"] = camera
    diagnostics["dropped"] = dropped[:8]
    diagnostics["dropped_count"] = len(dropped) + (len(moments) - len(kept))
    diagnostics["kept_moments"] = len(kept)
    diagnostics["empty_reason"] = (
        ""
        if kept
        else ("all_moments_dropped" if raw_items else "model_returned_no_moments")
    )
    _log(f"luna_result frames={len(frames)} kept={len(kept)} cam={camera['detected']}")
    return kept, model, diagnostics


def _attach_words(
    moments: list[dict[str, Any]], words: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Prefer Whisper word timings over Luna's — karaoke captions need ASR clocks."""
    for moment in moments:
        attached = [
            w
            for w in words
            if w["end_ms"] >= moment["start_ms"] and w["start_ms"] <= moment["end_ms"]
        ]
        if attached:
            moment["words"] = attached
        elif not moment.get("words"):
            moment["words"] = []
    return moments


def uncovered_spike_windows(
    moments: list[dict[str, Any]],
    spikes: list[dict[str, Any]],
    duration_ms: int,
) -> list[dict[str, Any]]:
    """Loudness/chat peaks Luna did not already cover."""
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
    out: list[dict[str, Any]] = []
    for group in groups:
        at = int(group["time_ms"])
        if any(int(m["start_ms"]) <= at <= int(m["end_ms"]) for m in moments):
            continue
        start = max(0, min(at - 30_000, duration_ms - 60_000))
        end = min(duration_ms, start + 60_000)
        out.append(
            {
                "time_ms": at,
                "start_ms": start,
                "end_ms": max(start + 1, end),
                "kinds": sorted(group["kinds"]),
            }
        )
    return out


def label_uncovered_spikes_with_luna(
    *,
    moments: list[dict[str, Any]],
    spikes: list[dict[str, Any]],
    transcript_text: str,
    transcript_words: list[dict[str, Any]],
    frames: list[tuple[Path, int]],
    duration_ms: int,
    client: Any | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Second Luna pass so loudness/chat peaks get title, description, words."""
    windows = uncovered_spike_windows(moments, spikes, duration_ms)
    meta: dict[str, Any] = {"spike_windows": len(windows), "spike_labeled": 0}
    if not windows:
        return moments, meta
    labeled, _, diag = luna_analyze(
        transcript_text=transcript_text,
        transcript_words=transcript_words,
        frames=frames[:8] if len(frames) > 8 else frames,
        signals=[
            {"kind": k, "time_ms": int(w["time_ms"])}
            for w in windows
            for k in w["kinds"]
        ],
        client=client,
    )
    meta["spike_parse_ok"] = bool(diag.get("parse_ok"))
    for moment in labeled:
        kinds = sorted(
            {
                k
                for w in windows
                if int(moment["start_ms"]) <= int(w["time_ms"]) <= int(moment["end_ms"])
                for k in w["kinds"]
            }
        ) or list(windows[0]["kinds"])
        moment["triggers"] = kinds
        moment["score"] = max(float(moment["score"]), 0.74 if len(kinds) > 1 else 0.58)
    meta["spike_labeled"] = len(labeled)
    return _dedupe(list(moments) + labeled), meta


def post_analysis_result(payload: dict[str, Any]) -> bool:
    """POST analysis JSON to the API persist hook (derived from EVENT_URL)."""
    event_url = (os.environ.get("EVENT_URL") or "").strip()
    hook = (os.environ.get("HOOK") or os.environ.get("INGEST_HOOK_SECRET") or "").strip()
    if not event_url:
        _log("post_analysis_fail no_event_url")
        return False
    if event_url.rstrip("/").endswith("/event"):
        url = event_url.rstrip("/")[: -len("/event")] + "/segment-analysis"
    else:
        url = event_url.rstrip("/") + "/segment-analysis"
    if "ingest_secret=" not in url and hook:
        url = f"{url}{'&' if '?' in url else '?'}ingest_secret={hook}"
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Streamclip-Ingest-Secret": hook,
        },
    )
    for attempt in range(1, 5):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
                _log(f"post_analysis_ok seq={payload.get('sequence')} n={attempt}")
                return True
        except urllib.error.HTTPError as exc:
            _log(f"post_analysis_http status={exc.code} n={attempt}")
            if 400 <= exc.code < 500 and exc.code != 429:
                return False
        except Exception as exc:  # noqa: BLE001
            _log(f"post_analysis_fail n={attempt} err={exc}")
        time.sleep(min(8, attempt * 2))
    return False


def _segment_signals(
    wav: bytes, chat_times_ms: list[int] | None
) -> tuple[list[dict[str, Any]], int]:
    duration_ms = (len(_pcm(wav)) // 2) * 1000 // 16000 if wav else 300_000
    spikes = [{"kind": "audio", "time_ms": at} for at in audio_spike_times(wav)]
    spikes.extend(
        {"kind": "chat", "time_ms": at}
        for at in chat_spike_times(list(chat_times_ms or []), duration_ms)
    )
    return spikes, duration_ms


def analyze_segment_file(
    *,
    video_path: Path,
    stream_session_id: str,
    sequence: int,
    storage_key: str,
    size_bytes: int = 0,
    chat_times_ms: list[int] | None = None,
) -> dict[str, Any]:
    """Full local pipeline for one 5-min MP4. Returns the payload posted to the API."""
    size_bytes = size_bytes or (video_path.stat().st_size if video_path.is_file() else 0)
    with tempfile.TemporaryDirectory(prefix="streamclip-onbox-") as tmp:
        tmp_dir = Path(tmp)
        frames_dir = tmp_dir / "frames"
        wav_path = tmp_dir / "audio.wav"
        frames = extract_frames(video_path, frames_dir)
        transcript_text = ""
        words: list[dict[str, Any]] = []
        wav = wav_path.read_bytes() if extract_audio_wav(video_path, wav_path) else b""
        if wav:
            transcript_text, words = transcribe(wav, storage_key)
        spikes, audio_duration_ms = _segment_signals(wav, chat_times_ms)
        probed_ms = probe_duration_ms(video_path)
        # Prefer the real media length so billed usage matches analysis time.
        duration_ms = probed_ms or audio_duration_ms
        moments: list[dict[str, Any]] = []
        model = (os.environ.get("BEDROCK_MODEL") or DEFAULT_MODEL).strip()
        provider = "bedrock"
        diagnostics: dict[str, Any] = {
            "frames": 0,
            "transcript_chars": len(transcript_text),
            "word_count": len(words),
            "transcript_preview": _clip(transcript_text, 120),
            "model": model,
            "camera": {"detected": False, "x": 960, "y": 200},
        }
        if frames or transcript_text.strip():
            try:
                moments, model, diagnostics = luna_analyze(
                    transcript_text=transcript_text,
                    transcript_words=words,
                    frames=frames,
                    signals=spikes,
                )
                diagnostics["frames"] = len(frames)
            except Exception as exc:
                provider = "bedrock_failed"
                diagnostics["empty_reason"] = "luna_error"
                diagnostics["error"] = _clip(exc, 300)
                diagnostics["frames"] = len(frames)
                _log(f"luna_fail seq={sequence} err={exc}")
        elif not spikes:
            provider = "skipped_no_media"
            diagnostics["empty_reason"] = "no_frames_no_transcript"
            _log(f"skip_no_media seq={sequence} size={size_bytes}")

        if spikes and provider != "skipped_no_media":
            try:
                moments, spike_meta = label_uncovered_spikes_with_luna(
                    moments=moments,
                    spikes=spikes,
                    transcript_text=transcript_text,
                    transcript_words=words,
                    frames=frames,
                    duration_ms=duration_ms,
                )
                diagnostics.update(spike_meta)
            except Exception as exc:
                provider = "bedrock_failed"
                diagnostics["spike_label_error"] = _clip(exc, 300)
                _log(f"luna_spike_label_fail seq={sequence} err={exc}")

        moments = _attach_words(moments, words)
        diagnostics["frames"] = max(int(diagnostics.get("frames") or 0), len(frames))
        diagnostics["duration_ms"] = duration_ms
        diagnostics["spikes"] = [
            {"kind": s["kind"], "time_ms": s["time_ms"]} for s in spikes[:12]
        ]
        payload = {
            "stream_session_id": stream_session_id,
            "sequence": sequence,
            "storage_key": storage_key,
            "size_bytes": size_bytes,
            "moments": moments,
            "transcript_text": transcript_text,
            "transcript_words": words,
            "frames": len(frames),
            "model": model,
            "provider": provider,
            "diagnostics": diagnostics,
        }
        ok = post_analysis_result(payload)
        payload["posted"] = ok
        _log(
            f"analyze_done seq={sequence} frames={len(frames)} "
            f"moments={len(moments)} words={len(words)} "
            f"chars={len(transcript_text)} provider={provider} "
            f"reason={diagnostics.get('empty_reason') or 'highlights'} "
            f"posted={ok} key={storage_key}"
        )
        return payload
