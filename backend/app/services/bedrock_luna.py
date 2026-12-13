"""Bedrock multimodal analysis with OpenAI GPT-6 Luna.

Given low-def WebP frames (12/min) + a full 5-minute transcript, returns
non-overlapping viral moments (30-60 s, prefer 60 s), word timings, virality
score, title, hashtagged description, and optional streamer-cam position on a
1920x1080 plane. The HD segment itself is never re-encoded for analysis.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import structlog

from app.core.config import Settings

log = structlog.get_logger(__name__)

DEFAULT_MODEL = "global.openai.gpt-6-luna"
DEFAULT_REGION = "eu-north-1"
# Bedrock has no per-AZ endpoint. These three zones share eu-north-1.
STOCKHOLM_AZS = ("eu-north-1a", "eu-north-1b", "eu-north-1c")


def bedrock_runtime_region(value: str | None) -> str:
    """Map eu-north-1a, 1b or 1c onto the Stockholm runtime."""
    raw = (value or "").strip()
    if raw in STOCKHOLM_AZS or raw.startswith("eu-north-1"):
        return "eu-north-1"
    return raw or DEFAULT_REGION


def bedrock_model_id(model: str | None, region: str) -> str:
    """The US profile cannot be called from Stockholm. Use the global one."""
    chosen = (model or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    if region == "eu-north-1" and chosen.startswith("us."):
        return "global." + chosen[3:]
    return chosen
MIN_MOMENT_MS = 60_000
MAX_MOMENT_MS = 60_000
TARGET_MOMENT_MS = 60_000


@dataclass(frozen=True, slots=True)
class CameraBox:
    detected: bool
    x: int  # centre on 1920x1080
    y: int


@dataclass(frozen=True, slots=True)
class ViralMoment:
    start_ms: int
    end_ms: int
    score: float
    title: str
    description: str
    hashtags: list[str]
    words: list[dict[str, Any]]
    camera: CameraBox
    category: str = "punchline"
    triggers: tuple[str, ...] = ()
    taste_delta: float = 0.0


SYSTEM_PROMPT = """Tu analyses un extrait de live de 5 minutes (images + transcription).
Repère les moments viraux pour Shorts/TikTok/Reels.

Règles strictes:
- Chaque moment dure exactement 60 secondes.
- Les moments ne se chevauchent pas.
- Timestamps relatifs à l'extrait (0 = début des 5 minutes), en millisecondes.
- Inclus les timings mot à mot couvrant le moment.
- Le moment fort (peak_ms) est au milieu du clip, vers 30 secondes.
  start_ms est environ 30 s avant, end_ms environ 30 s après. On voit ce qui y
  mène, le moment, puis la suite. Ne commence pas le clip sur le moment fort.
- Pour CHAQUE signal audio/chat fourni, produis un moment qui couvre ce time_ms avec titre + description.
- Priorité visuelle: garde un moment seulement s'il y a du mouvement / gameplay / action
  à l'écran. Rejette AFK (facecam vide), BRB, menus figés, image quasi statique longtemps.
  Une réaction audio seule ne suffit pas si l'écran ne bouge pas. Chat en feu sur un
  live vide / AFK: moments: [] — le chat ne suffit jamais sans action visuelle.
- Regarde la facecam AVANT de scorer le jeu. Streamer endormi (yeux fermés, allongé,
  immobile, ne réagit pas) pendant qu'un jeu tourne en fond: ce n'est PAS un highlight.
  presence="asleep" et moments: []. Le gameplay de fond ne compte pas, même une
  victoire. Ne le score jamais à 1. S'il est éveillé et réagit: presence="awake".
- Score de viralité entre 0 et 1. 0.85 ou plus UNIQUEMENT si la minute a un aboutissement
  ET que le streamer est éveillé et réagit. L'action se résout (victoire, échec, reveal),
  on apprend quelque chose, ou le plan arrêterait un scroll. Beaucoup d'action dont le
  résultat est vide (farm, marche, combat qui ne mène nulle part) n'est PAS un highlight:
  ne le renvoie pas, et ne le score jamais à 1. payoff = outcome | reveal | punchline | attention.
  Sans ce payoff, score <= 0.6.
- Titre accrocheur + description avec hashtags.
- TOUJOURS renseigner la webcam streamer au niveau racine (même si moments est vide).
  Localise le cadre facecam où qu'il soit (coin, centre-droit…). Si visible,
  camera.detected=true et (x,y)=centre exact du cadre sur 1920x1080 mesuré sur
  les frames. Ne copie JAMAIS les coordonnées d'exemple du schéma. Sinon detected=false.
- Réponds UNIQUEMENT en JSON valide, schéma:
{
  "presence": "awake",
  "camera": {"detected": true, "x": 1, "y": 1},
  "moments": [
    {
      "start_ms": 0,
      "end_ms": 60000,
      "peak_ms": 30000,
      "score": 0.8,
      "payoff": "outcome",
      "presence": "awake",
      "title": "...",
      "description": "... #tag",
      "hashtags": ["#tag"],
      "category": "punchline",
      "words": [{"text":"mot","start_ms":0,"end_ms":200}],
      "camera": {"detected": true, "x": 1, "y": 1}
    }
  ]
}
Si aucun moment viral: {"presence": "awake", "camera": {"detected": false, "x": 960, "y": 200}, "moments": []}.
Streamer endormi: {"presence": "asleep", "camera": {"detected": true, "x": 1, "y": 1}, "moments": []}.
"""

# A perfect score is only kept when Luna names why the minute is worth posting.
PAYOFF_OK = frozenset({"outcome", "reveal", "punchline", "attention"})
PAYOFF_DROP = frozenset({"none", "action", "busy", "asleep", "sleeping", "afk"})
# Facecam asleep or gone. A game running behind that is not a highlight.
ASLEEP_PRESENCE = frozenset(
    {
        "asleep",
        "sleeping",
        "sleep",
        "dormant",
        "unconscious",
        "dort",
        "dors",
        "dormir",
        "endormi",
        "endormie",
        "sommeil",
        "afk",
        "away",
        "absent",
        "brb",
    }
)


def streamer_is_asleep(presence: Any) -> bool:
    """True when Luna says the streamer is asleep, AFK, or out of frame."""
    return str(presence or "").strip().lower() in ASLEEP_PRESENCE


# The highlighted moment sits in the middle of the minute.
PEAK_AT_MS = 30_000


def place_payoff_window(
    start: int, end: int, peak: int | None, *, segment_ms: int = 300_000
) -> tuple[int, int]:
    """Put the highlighted moment about 30s into the minute.

    A missing peak means the clip opened on that moment. Near the start or the
    end of the segment the peak cannot sit in the middle; the minute still stays
    inside the segment.
    """
    start = max(0, int(start))
    if peak is None:
        peak_at = start
    else:
        try:
            peak_at = int(peak)
        except (TypeError, ValueError):
            peak_at = start
    peak_at = max(0, min(segment_ms, peak_at))
    new_start = peak_at - PEAK_AT_MS
    new_end = new_start + MIN_MOMENT_MS
    if new_start < 0:
        new_start = 0
        new_end = MIN_MOMENT_MS
    if new_end > segment_ms:
        new_end = segment_ms
        new_start = max(0, new_end - MIN_MOMENT_MS)
    if new_end - new_start < MIN_MOMENT_MS:
        new_end = min(segment_ms, new_start + MIN_MOMENT_MS)
    if new_end - new_start < MIN_MOMENT_MS:
        new_start = max(0, new_end - MIN_MOMENT_MS)
    return new_start, new_end


def restrain_score(score: float, payoff: Any, presence: Any = None) -> float | None:
    """Drop empty action and a sleeping streamer. Cap a 0.85+ score with no payoff.

    ``None`` means the moment must not be saved. Older agents omit ``payoff``;
    those perfect scores are pulled down to 0.6 so they are not auto-posted.
    A game running behind a sleeping or absent streamer is dropped outright.
    """
    if streamer_is_asleep(presence) or streamer_is_asleep(payoff):
        return None
    label = str(payoff or "").strip().lower()
    if label in PAYOFF_OK:
        return score
    if label in PAYOFF_DROP:
        return None
    if score >= 0.85:
        return 0.6
    return score


def _clamp_moment(raw: dict[str, Any]) -> ViralMoment | None:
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
    start, end = place_payoff_window(start, end, raw.get("peak_ms"))
    cam_raw = raw.get("camera") or {}
    cam_x = max(0, min(1919, int(cam_raw.get("x") or 960)))
    cam_y = max(0, min(1079, int(cam_raw.get("y") or 200)))
    cam_detected = bool(cam_raw.get("detected"))
    # Reject prompt-schema echoes (packed sample was 1400,480 → gameplay crop).
    if cam_detected and (cam_x, cam_y) in {(1, 1), (1400, 480)}:
        cam_detected = False
        cam_x, cam_y = 960, 200
    camera = CameraBox(detected=cam_detected, x=cam_x, y=cam_y)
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
    score = max(0.0, min(1.0, float(raw.get("score") or 0)))
    restrained = restrain_score(score, raw.get("payoff"), raw.get("presence"))
    if restrained is None:
        return None
    return ViralMoment(
        start_ms=max(0, start),
        end_ms=min(300_000, end),
        score=restrained,
        title=str(raw.get("title") or "Moment fort")[:200],
        description=desc[:2000],
        hashtags=hashtags,
        words=words,
        camera=camera,
        category=str(raw.get("category") or "punchline")[:32],
    )


def _dedupe_non_overlapping(moments: list[ViralMoment]) -> list[ViralMoment]:
    ordered = sorted(moments, key=lambda m: (-m.score, m.start_ms))
    kept: list[ViralMoment] = []
    for moment in ordered:
        if any(not (moment.end_ms <= k.start_ms or moment.start_ms >= k.end_ms) for k in kept):
            continue
        kept.append(moment)
    return sorted(kept, key=lambda m: m.start_ms)


def _parse_json_payload(text: str) -> dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    return json.loads(text)


class BedrockLuna:
    def __init__(self, settings: Settings) -> None:
        from app.aws.session import boto3_session

        region = bedrock_runtime_region(settings.bedrock_region)
        self.model_id = bedrock_model_id(settings.bedrock_model, region)
        self._client = boto3_session(settings).client("bedrock-runtime", region_name=region)

    def analyze(
        self,
        *,
        transcript_text: str,
        transcript_words: list[dict[str, Any]],
        frame_paths: list[Path],
        max_frames: int = 60,
        taste: str = "",
    ) -> list[ViralMoment]:
        """Send frames (about 1/5s -> ~60 for 5 min) + transcript to GPT-6 Luna."""
        sampled = frame_paths[:max_frames]
        # Same clock as the on-box path: word timings and frame times are
        # milliseconds from the start of this 5-minute segment (one frame / 5s).
        content: list[dict[str, Any]] = []
        brief = (taste or "").strip()
        if brief:
            content.append({"text": brief[:800]})
        content.append(
            {
                "text": (
                    "Horloge unique: words.start_ms et frames.time_ms sont en "
                    "millisecondes depuis le debut de l'extrait. Cale chaque moment "
                    "sur les mots parles.\n"
                    f"Transcription complete ({len(transcript_words)} mots):\n"
                    f"{transcript_text[:12000]}\n\n"
                    "Mots JSON: "
                    + json.dumps(
                        [
                            {
                                "text": str(word.get("text") or ""),
                                "start_ms": int(word.get("start_ms") or 0),
                                "end_ms": int(word.get("end_ms") or 0),
                            }
                            for word in transcript_words[:2000]
                            if isinstance(word, dict)
                        ],
                        ensure_ascii=False,
                    )
                )
            }
        )
        for index, path in enumerate(sampled):
            data = path.read_bytes()
            content.append({"text": f"frame at {index * 5000} ms"})
            content.append(
                {
                    "image": {
                        "format": _image_format(path),
                        "source": {"bytes": data},
                    }
                }
            )

        response = self._client.converse(
            modelId=self.model_id,
            system=[{"text": SYSTEM_PROMPT}],
            messages=[{"role": "user", "content": content}],
            # GPT-6 Luna on Bedrock rejects `temperature` (ValidationException).
            inferenceConfig={"maxTokens": 4096},
        )
        parts = response.get("output", {}).get("message", {}).get("content", [])
        text = " ".join(p.get("text", "") for p in parts if "text" in p)
        usage = response.get("usage") or {}
        stop_reason = response.get("stopReason")
        try:
            payload = _parse_json_payload(text)
        except json.JSONDecodeError:
            log.error(
                "bedrock_luna_invalid_json",
                model=self.model_id,
                frames=len(sampled),
                transcript_chars=len(transcript_text),
                words=len(transcript_words),
                stop_reason=stop_reason,
                input_tokens=usage.get("inputTokens"),
                output_tokens=usage.get("outputTokens"),
                preview=text[:800],
            )
            return []
        raw_items = payload.get("moments") or []
        if streamer_is_asleep(payload.get("presence")):
            log.info(
                "bedrock_luna_streamer_asleep",
                model=self.model_id,
                frames=len(sampled),
                raw_moments=len(raw_items) if isinstance(raw_items, list) else 0,
            )
            return []
        moments: list[ViralMoment] = []
        dropped = 0
        seg_raw = payload.get("camera") or {}
        seg_x = max(0, min(1919, int(seg_raw.get("x") or 960)))
        seg_y = max(0, min(1079, int(seg_raw.get("y") or 200)))
        seg_detected = bool(seg_raw.get("detected"))
        if seg_detected and (seg_x, seg_y) in {(1, 1), (1400, 480)}:
            seg_detected = False
            seg_x, seg_y = 960, 200
        segment_camera = CameraBox(detected=seg_detected, x=seg_x, y=seg_y)
        for item in raw_items:
            if not isinstance(item, dict):
                dropped += 1
                continue
            moment = _clamp_moment(item)
            if moment is None:
                dropped += 1
                continue
            moments.append(moment)
        kept = _dedupe_non_overlapping(moments)
        if segment_camera.detected:
            kept = [
                replace(moment, camera=segment_camera)
                if not moment.camera.detected
                else moment
                for moment in kept
            ]
        log.info(
            "bedrock_luna_result",
            model=self.model_id,
            frames=len(sampled),
            transcript_chars=len(transcript_text),
            words=len(transcript_words),
            stop_reason=stop_reason,
            input_tokens=usage.get("inputTokens"),
            output_tokens=usage.get("outputTokens"),
            raw_moments=len(raw_items) if isinstance(raw_items, list) else 0,
            kept_moments=len(kept),
            dropped=dropped,
            camera_detected=segment_camera.detected or any(m.camera.detected for m in kept),
            preview=text[:800],
        )
        return kept


def moments_to_json(moments: list[ViralMoment]) -> list[dict[str, Any]]:
    return [
        {
            "start_ms": m.start_ms,
            "end_ms": m.end_ms,
            "score": m.score,
            "title": m.title,
            "description": m.description,
            "hashtags": m.hashtags,
            "category": m.category,
            "words": m.words,
            "camera": {"detected": m.camera.detected, "x": m.camera.x, "y": m.camera.y},
            "triggers": list(m.triggers),
        }
        for m in moments
    ]


_IMAGE_FORMATS = {
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".png": "png",
    ".gif": "gif",
    ".webp": "webp",
}


def _image_format(path: Path) -> str:
    return _IMAGE_FORMATS.get(path.suffix.lower(), "webp")


def encode_frame_b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")
