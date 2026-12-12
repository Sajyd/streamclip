#!/usr/bin/env python3
"""On-box 5-min segment analysis for the dedicated :8080 agent.

Runs on the EC2 spot with stdlib + boto3 (installed at boot):
  keyframes at fixed times → shared Whisper spot (word times) → Amazon
  Transcribe fallback (word times, same box) → Bedrock GPT-6 Luna →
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
import uuid
from array import array
from pathlib import Path
from statistics import median
from typing import Any

# One still every 10s (≤24 per 5-min window). Keyframe-only so the decoder
# does not fight the RTMP reader on a 2 vCPU box.
FRAME_EVERY_SEC = 10
MAX_FRAMES = 30
EXTRACT_TIMEOUT_S = 20
MIN_MOMENT_MS = 60_000
MAX_MOMENT_MS = 60_000
TARGET_MOMENT_MS = 60_000
DEFAULT_MODEL = "global.openai.gpt-6-luna"
DEFAULT_BEDROCK_REGION = "eu-north-1"

SYSTEM_PROMPT = """Tu analyses un extrait de live de 5 minutes (images + transcription).
Repère les moments viraux pour Shorts/TikTok/Reels.

Règles strictes:
- Chaque moment dure exactement 60 secondes.
- Les moments ne se chevauchent pas.
- start_ms et end_ms sont relatifs au début de cet extrait, en millisecondes.
- Le JSON words (ASR FastWhisper) donne start_ms/end_ms de chaque mot. Cale la
  réaction après le payoff sur ces horodatages, et l'action d'avant sur les frames.
- Le JSON frames donne time_ms de chaque image. Même horloge que words (ms depuis le début).
- Priorité visuelle: ne garde un moment QUE s'il y a du mouvement / gameplay / action
  à l'écran (jeu qui avance, cutscene, interaction, changement de plan net).
- Rejette: streamer AFK (facecam vide, dos tourné, hors cadre longtemps), écran BRB,
  menu / lobby figé, image quasi identique sur plusieurs frames, contenu statique
  prolongé. Une réaction audio seule ne suffit PAS si l'image ne bouge pas.
- Chat en feu / spam / emotes sur un live vide ou AFK: moments: []. Le chat n'est
  jamais un signal suffisant sans action visuelle à l'écran.
- Les labels "same" sur une frame indiquent une image identique à une précédente:
  traite ces plages comme statiques.
- Choisis le moment le plus viral. Les 60 s montrent l'action qui y mène, le
  payoff, puis la réaction après. start_ms est avant cette action, jamais sur
  le payoff. peak_ms est le payoff: il reste dans la fenêtre, avec la réaction
  encore après. Ne coupe ni l'action qui produit le moment, ni la réaction
  qui le suit.
- Résultat de match (top 1, écran de victoire, placement, dernière manche — TFT
  ou autre combat): le payoff est la bannière, mais l'action est le combat qui
  la produit. start_ms est AVANT le début de ce dernier combat, pour que tout
  le fight tienne dans les 60 s. peak_ms est la bannière, près de la FIN de la
  fenêtre, jamais au début. Ne démarre pas sur la victoire ni dans les
  dernières secondes du fight.
- Un enchaînement (plusieurs KO, ace, team wipe, série, multi-kill) est UN seul
  moment. start_ms est le PREMIER KO, jamais le dernier ni la bannière de score.
  peak_ms est le dernier KO ou la bannière ("enchaînement de 5 KO"). Les 60 s
  contiennent chaque KO de la série qui tient dans la minute, puis la réaction.
  Ne commence pas le clip sur le 5e KO.
- Place cette fenêtre sur les frames de l'action et sur les mots de la réaction
  (cri, let's go, rire, suite).
- S'il n'y a pas de réaction claire OU pas d'action visuelle: moments: [].
- Score de viralité entre 0 et 1. 0.85 ou plus UNIQUEMENT si la minute a un aboutissement:
  l'action se résout (victoire, échec, reveal), on apprend quelque chose, ou le plan
  arrêterait un scroll. Beaucoup d'action dont le résultat est vide (farm, marche,
  combat qui ne mène nulle part) n'est PAS un highlight: ne le renvoie pas, et ne
  le score jamais à 1. payoff = outcome | reveal | punchline | attention.
  Sans ce payoff, score <= 0.6.
- Titre accrocheur + description avec hashtags.
- Ne renvoie PAS de words dans les moments (les timings ASR sont déjà fournis).
- TOUJOURS renseigner la webcam streamer au niveau racine (même si moments est vide).
  Localise le cadre facecam où qu'il soit (coin, centre-droit…). Si visible,
  camera.detected=true et (x,y)=centre exact du cadre sur 1920x1080 mesuré sur
  les frames. Ne copie JAMAIS les coordonnées d'exemple du schéma. Sinon detected=false.
- Réponds UNIQUEMENT en JSON valide, schéma:
{
  "camera": {"detected": true, "x": 1, "y": 1},
  "moments": [
    {
      "start_ms": 0,
      "end_ms": 60000,
      "peak_ms": 30000,
      "score": 0.8,
      "payoff": "outcome",
      "title": "...",
      "description": "... #tag",
      "hashtags": ["#tag"],
      "category": "punchline",
      "camera": {"detected": true, "x": 1, "y": 1}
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


def _media_duration_ms(probed: int | None, audio_ms: int) -> int:
    """Duration written into the analysis payload.

    ffprobe on a fragmented MP4 often returns about a second. The decoded
    audio length is the real cut; a missing probe must not bill that second.
    """
    window_ms = 300_000
    if probed and probed >= 15_000:
        return min(probed, window_ms)
    if audio_ms >= 15_000:
        return min(audio_ms, window_ms)
    if probed and probed > 0:
        return min(probed, window_ms)
    if audio_ms > 0:
        return min(audio_ms, window_ms)
    return window_ms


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
            # 480p keeps facecam readable for Luna (360p often missed the overlay).
            "scale=-2:480",
            "-q:v",
            "7",
            str(dest),
        ]
        _run_ffmpeg(grab, timeout=EXTRACT_TIMEOUT_S)
        if not dest.is_file() or dest.stat().st_size <= 500:
            break
        found.append((dest, time_ms))
    _log(f"extract_frames_ok count={len(found)}")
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


_ASR_ERROR = ""
# Shared GPU first; short probe when Transcribe can cover the miss.
_SPOT_LOOKUP_ATTEMPTS = 2
_SPOT_HEALTH_POLLS = 6
_SPOT_HEALTH_SLEEP_S = 3
_TRANSCRIBE_POLL_S = 2
_TRANSCRIBE_MAX_WAIT_S = 120


def _asr_note(reason: str) -> None:
    global _ASR_ERROR
    _ASR_ERROR = reason[:160]
    if reason:
        _log(f"asr_error {reason[:160]}")


def _want_spot(provider: str) -> bool:
    return provider in ("", "whisper", "bedrock", "voxtral", "transcribe")


def _s3_bucket() -> str:
    """Bucket name from the process env, or the boot file if systemd dropped it."""
    value = (os.environ.get("S3_BUCKET") or "").strip().strip("'\"")
    if value:
        return value
    try:
        for raw in Path("/etc/streamclip/agent.env").read_text().splitlines():
            if raw.startswith("S3_BUCKET="):
                return raw.split("=", 1)[1].strip().strip("'\"")
    except OSError:
        return ""
    return ""


def _transcribe_fallback_ready(storage_key: str) -> bool:
    return bool(_s3_bucket() and storage_key.strip())


def _aws_region() -> str:
    return _bedrock_region(
        os.environ.get("AWS_REGION") or os.environ.get("BEDROCK_REGION") or ""
    )


def _words_from_transcribe(payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """Amazon Transcribe JSON: items[].start_time/end_time in seconds."""
    results = payload.get("results") if isinstance(payload.get("results"), dict) else {}
    words: list[dict[str, Any]] = []
    for item in results.get("items") or []:
        if str(item.get("type") or "") != "pronunciation":
            continue
        alts = item.get("alternatives") or []
        text = str((alts[0] if alts else {}).get("content") or "").strip()
        if not text:
            continue
        try:
            start_ms = int(float(item.get("start_time", 0)) * 1000)
            end_ms = int(float(item.get("end_time", 0)) * 1000)
        except (TypeError, ValueError):
            continue
        words.append({"text": text, "start_ms": start_ms, "end_ms": max(start_ms + 1, end_ms)})
    transcripts = results.get("transcripts") or []
    text = ""
    if transcripts:
        text = str((transcripts[0] or {}).get("transcript") or "").strip()
    if not text:
        text = " ".join(word["text"] for word in words)
    return text, words


def _transcribe_spot(audio: bytes, *, allow_fallback: bool) -> tuple[str, list[dict[str, Any]], str]:
    """Ask the shared Whisper GPU. Returns (text, words, error)."""
    lookup = _asr_lookup_url()
    hook = os.environ.get("HOOK") or ""
    if not lookup or not hook:
        return "", [], "no_hook"
    # With Transcribe ready, one short probe then fall through.
    attempts = 1 if allow_fallback else _SPOT_LOOKUP_ATTEMPTS
    polls = 3 if allow_fallback else _SPOT_HEALTH_POLLS
    payload: dict[str, Any] | None = None
    reason = "no_spot"
    for attempt in range(1, attempts + 1):
        info = _asr_get(lookup, hook, 12) or {}
        host = str(info.get("url") or "").rstrip("/")
        if not host:
            reason = str(info.get("error") or "no_spot")[:80]
            time.sleep(2)
            continue
        ready = False
        for _poll in range(polls):
            if _asr_get(host + "/health", hook, 4):
                ready = True
                break
            time.sleep(_SPOT_HEALTH_SLEEP_S)
        if not ready:
            reason = "unhealthy"
            continue
        try:
            req = urllib.request.Request(  # noqa: S310
                host + "/transcribe",
                data=audio,
                method="POST",
                headers={
                    "Content-Type": "audio/wav",
                    "X-Streamclip-Ingest-Secret": hook,
                },
            )
            with urllib.request.urlopen(req, timeout=600) as resp:  # noqa: S310
                payload = json.loads(resp.read().decode() or "{}")
            break
        except urllib.error.HTTPError as exc:
            reason = f"http_{exc.code}"
            if exc.code in (400, 401):
                return "", [], reason
        except Exception as exc:  # noqa: BLE001
            reason = f"err_{type(exc).__name__}"
    if not payload:
        return "", [], reason
    text, words = _words_from_spot(payload)
    if not text and not words:
        return "", [], "empty_transcript"
    return text, words, ""


def _boto3():
    import boto3  # type: ignore[import-untyped]

    return boto3


def _transcribe_aws(storage_key: str) -> tuple[str, list[dict[str, Any]], str]:
    """Amazon Transcribe on the analysis spot — word timings, no extra GPU."""
    bucket = _s3_bucket()
    key = storage_key.strip().lstrip("/")
    if not bucket or not key:
        return "", [], "no_s3"
    try:
        boto3 = _boto3()
    except ImportError as exc:
        return "", [], f"no_boto3:{exc}"
    region = _aws_region()
    client = boto3.client("transcribe", region_name=region)
    job = f"sc-{uuid.uuid4().hex[:16]}"
    media_format = "mp4" if key.lower().endswith(".mp4") else "wav"
    uri = f"s3://{bucket}/{key}"
    try:
        client.start_transcription_job(
            TranscriptionJobName=job,
            Media={"MediaFileUri": uri},
            MediaFormat=media_format,
            IdentifyLanguage=True,
        )
    except Exception as exc:  # noqa: BLE001
        return "", [], f"transcribe_start:{type(exc).__name__}"
    deadline = time.time() + _TRANSCRIBE_MAX_WAIT_S
    status = "IN_PROGRESS"
    transcript_uri = ""
    failure = ""
    while time.time() < deadline:
        try:
            row = client.get_transcription_job(TranscriptionJobName=job)
        except Exception as exc:  # noqa: BLE001
            return "", [], f"transcribe_poll:{type(exc).__name__}"
        job_info = (row or {}).get("TranscriptionJob") or {}
        status = str(job_info.get("TranscriptionJobStatus") or "")
        if status == "COMPLETED":
            transcript_uri = str((job_info.get("Transcript") or {}).get("TranscriptFileUri") or "")
            break
        if status == "FAILED":
            failure = str(job_info.get("FailureReason") or "failed")[:120]
            break
        time.sleep(_TRANSCRIBE_POLL_S)
    try:
        client.delete_transcription_job(TranscriptionJobName=job)
    except Exception:  # noqa: BLE001
        pass
    if status != "COMPLETED" or not transcript_uri:
        return "", [], failure or (f"transcribe_{status.lower() or 'timeout'}")
    try:
        with urllib.request.urlopen(transcript_uri, timeout=60) as resp:  # noqa: S310
            payload = json.loads(resp.read().decode() or "{}")
    except Exception as exc:  # noqa: BLE001
        return "", [], f"transcribe_fetch:{type(exc).__name__}"
    text, words = _words_from_transcribe(payload if isinstance(payload, dict) else {})
    if not text and not words:
        return "", [], "transcribe_empty"
    return text, words, ""


def transcribe(audio: bytes, storage_key: str = "") -> tuple[str, list[dict[str, Any]]]:
    """Whisper spot first; if cold, Amazon Transcribe (word timings) from this box."""
    provider = (os.environ.get("ASR_PROVIDER") or "whisper").strip().lower()
    if provider == "none":
        _asr_note("skipped_provider")
        return "", []
    if not audio and not storage_key:
        _asr_note("no_audio")
        return "", []

    can_fallback = _transcribe_fallback_ready(storage_key)
    spot_error = ""
    if _want_spot(provider) and audio:
        text, words, spot_error = _transcribe_spot(audio, allow_fallback=can_fallback)
        if text or words:
            _asr_note("")
            return text, words

    if can_fallback:
        text, words, aws_error = _transcribe_aws(storage_key)
        if text or words:
            _asr_note("")
            return text, words
        _asr_note(aws_error or spot_error or "transcribe_failed")
        return "", []

    _asr_note(spot_error or "no_spot")
    return "", []


# Prompt-schema samples Luna must not echo (see spike_signals._CAMERA_PROMPT_ECHO).
_CAMERA_PROMPT_ECHO = frozenset({(1, 1), (1400, 480)})


def _parse_camera(raw: Any) -> dict[str, Any]:
    cam = raw if isinstance(raw, dict) else {}
    x = max(0, min(1919, int(cam.get("x") or 960)))
    y = max(0, min(1079, int(cam.get("y") or 200)))
    detected = bool(cam.get("detected"))
    if detected and (x, y) in _CAMERA_PROMPT_ECHO:
        detected = False
        x, y = 960, 200
    return {"detected": detected, "x": x, "y": y}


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
    hashtags = [str(h) for h in (raw.get("hashtags") or [])][:12]
    desc = str(raw.get("description") or "").strip()
    if hashtags and not any(h in desc for h in hashtags):
        desc = (desc + " " + " ".join(hashtags)).strip()
    return {
        "start_ms": max(0, start),
        "end_ms": min(300_000, end),
        "score": max(0.0, min(1.0, float(raw.get("score") or 0))),
        "payoff": str(raw.get("payoff") or "")[:32],
        "peak_ms": raw.get("peak_ms"),
        "title": str(raw.get("title") or "Moment fort")[:200],
        "description": desc[:2000],
        "hashtags": hashtags,
        "category": str(raw.get("category") or "punchline")[:32],
        # Word timings come only from FastWhisper via _attach_words.
        "words": [],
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
) -> str:
    """JSON clock Luna uses to place a highlight inside the segment."""
    payload = {
        "clock": "ms_from_segment_start",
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
) -> list[dict[str, Any]]:
    """Timeline JSON, then each distinct JPEG labeled with its segment time.

    Repeating the same JPEG several times makes Bedrock bill 2 input tokens and
    ignore the transcript. Identical bytes are sent once; every timestamp stays
    in the JSON.
    """
    content: list[dict[str, Any]] = [
        {"text": _luna_timeline(transcript_text, transcript_words, frames)}
    ]
    seen: set[bytes] = set()
    for _path, time_ms in frames:
        data = _path.read_bytes()
        if data in seen:
            content.append({"text": f"frame at {time_ms} ms same"})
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
    content = _luna_content(transcript_text, transcript_words, frames)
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
    try:
        payload = _parse_json(text)
    except json.JSONDecodeError:
        diagnostics["parse_ok"] = False
        diagnostics["empty_reason"] = "invalid_json"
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
    return kept, model, diagnostics


def _attach_words(
    moments: list[dict[str, Any]], words: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Persist only FastWhisper timings — never Luna-invented words."""
    for moment in moments:
        moment["words"] = [
            w
            for w in words
            if w["end_ms"] >= moment["start_ms"] and w["start_ms"] <= moment["end_ms"]
        ]
    return moments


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
        asr_error = ""
        wav = wav_path.read_bytes() if extract_audio_wav(video_path, wav_path) else b""
        if not wav:
            asr_error = "extract_audio_fail"
        else:
            transcript_text, words = transcribe(wav, storage_key)
            if not transcript_text and not words:
                asr_error = _ASR_ERROR or "empty_transcript"
        probed_ms = probe_duration_ms(video_path)
        audio_duration_ms = (len(_pcm(wav)) // 2) * 1000 // 16000 if wav else 0
        # A fragmented MP4 often probes as ~0s. Prefer the audio length then,
        # otherwise the quota meter stays put while highlights are still cut.
        duration_ms = _media_duration_ms(probed_ms, audio_duration_ms)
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
        # Single Luna pass: frames + FastWhisper word timings (no spike signals).
        if frames or transcript_text.strip():
            try:
                moments, model, diagnostics = luna_analyze(
                    transcript_text=transcript_text,
                    transcript_words=words,
                    frames=frames,
                )
                diagnostics["frames"] = len(frames)
            except Exception as exc:
                provider = "bedrock_failed"
                diagnostics["empty_reason"] = "luna_error"
                diagnostics["error"] = _clip(exc, 300)
                diagnostics["frames"] = len(frames)
                _log(f"luna_fail seq={sequence} err={exc}")
        else:
            provider = "skipped_no_media"
            diagnostics["empty_reason"] = "no_frames_no_transcript"
            _log(f"skip_no_media seq={sequence} size={size_bytes}")

        # Loudness/chat spikes only after Luna — used by API fuse, not a 2nd pass.
        spikes, _ = _segment_signals(wav, chat_times_ms)
        moments = _attach_words(moments, words)
        diagnostics["frames"] = max(int(diagnostics.get("frames") or 0), len(frames))
        diagnostics["audio_bytes"] = len(wav)
        if asr_error:
            diagnostics["asr_error"] = asr_error
        elif transcript_text or words:
            diagnostics["asr_status"] = "ok"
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
        payload["posted"] = post_analysis_result(payload)
        _log(
            f"analyze_done seq={sequence} moments={len(moments)} "
            f"words={len(words)} posted={payload['posted']}"
        )
        return payload
