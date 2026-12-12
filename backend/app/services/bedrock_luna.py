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
- Pour CHAQUE signal audio/chat fourni, produis un moment qui couvre ce time_ms avec titre + description.
- Priorité visuelle: garde un moment seulement s'il y a du mouvement / gameplay / action
  à l'écran. Rejette AFK (facecam vide), BRB, menus figés, image quasi statique longtemps.
  Une réaction audio seule ne suffit pas si l'écran ne bouge pas. Chat en feu sur un
  live vide / AFK: moments: [] — le chat ne suffit jamais sans action visuelle.
- Score de viralité entre 0 et 1. 0.85 ou plus UNIQUEMENT si la minute a un aboutissement:
  l'action se résout (victoire, échec, reveal), on apprend quelque chose, ou le plan
  arrêterait un scroll. Beaucoup d'action dont le résultat est vide (farm, marche,
  combat qui ne mène nulle part) n'est PAS un highlight: ne le renvoie pas, et ne
  le score jamais à 1. payoff = outcome | reveal | punchline | attention.
  Sans ce payoff, score <= 0.6.
- Titre accrocheur + description avec hashtags.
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
      "words": [{"text":"mot","start_ms":0,"end_ms":200}],
      "camera": {"detected": true, "x": 1, "y": 1}
    }
  ]
}
Si aucun moment viral: {"camera": {"detected": false, "x": 960, "y": 200}, "moments": []}.
"""

# A perfect score is only kept when Luna names why the minute is worth posting.
PAYOFF_OK = frozenset({"outcome", "reveal", "punchline", "attention"})
PAYOFF_DROP = frozenset({"none", "action", "busy"})


# The 2–3s payoff must not be the first frame. Lead-in is 5–15s, 8s when we have to place it.
LEAD_MIN_MS = 5_000
LEAD_MAX_MS = 15_000
LEAD_TARGET_MS = 8_000

# "Enchaînement de 5 KO" is the banner after the chain. The clip has to open
# on the first KO, with that banner near the end of the minute.
_CHAIN_RE = re.compile(
    r"encha[iî]n\w*.{0,48}\b(?:k\.?o\.?s?|kills?)\b"
    r"|\b(?:k\.?o\.?s?|kills?)\b.{0,48}encha[iî]n"
    r"|\b[2-9]\s*k\.?o\.?s?\b"
    r"|\b(?:deux|trois|quatre|cinq|six|sept|huit)\s+k\.?o"
    r"|\b(?:double|triple)\s+(?:kill|k\.?o)\b"
    r"|\b(?:quadra|penta|pentakill|hexakill|quintuple|multi[- ]?kill|team ?wipe|killing spree)\b"
    r"|\bace\b",
    re.IGNORECASE,
)


def is_chain_moment(*parts: str) -> bool:
    """True when the moment is a multi-KO chain, not a single kill."""
    return _CHAIN_RE.search(" ".join(parts)) is not None


def place_payoff_window(
    start: int,
    end: int,
    peak: int | None,
    *,
    segment_ms: int = 300_000,
    chain: bool = False,
) -> tuple[int, int]:
    """Keep the action before the payoff and the reaction after it.

    A short lead (5–15s) stays put. A longer lead stays too: that is the action
    the moment comes from. A missing peak means the clip started on the payoff.
    A KO chain opens on the first kill: the banner sits near the end of the minute.
    """
    start = max(0, int(start))
    end = max(start + 1, int(end))
    if peak is None:
        peak_at = start
    else:
        try:
            peak_at = int(peak)
        except (TypeError, ValueError):
            peak_at = start
    peak_at = max(0, min(segment_ms, peak_at))
    if chain:
        return _place_chain_window(start, peak_at, segment_ms)
    lead = peak_at - start
    # Luna already included the action before the payoff. Keep it, and keep
    # a tail after the payoff for the reaction when the peak falls outside.
    if lead > LEAD_MAX_MS and peak_at >= start:
        if peak_at < start + MIN_MOMENT_MS:
            new_end = min(segment_ms, start + MIN_MOMENT_MS)
            if new_end - start < MIN_MOMENT_MS:
                start = max(0, new_end - MIN_MOMENT_MS)
            return start, new_end
        new_end = min(segment_ms, peak_at + LEAD_TARGET_MS)
        new_start = max(0, new_end - MIN_MOMENT_MS)
        if new_end - new_start < MIN_MOMENT_MS:
            new_start = max(0, new_end - MIN_MOMENT_MS)
        return new_start, new_end
    if LEAD_MIN_MS <= lead <= LEAD_MAX_MS and end - start == MIN_MOMENT_MS:
        return start, end
    desired = LEAD_TARGET_MS if lead < LEAD_MIN_MS else LEAD_MAX_MS
    new_start = max(0, peak_at - desired)
    new_end = min(segment_ms, new_start + MIN_MOMENT_MS)
    if new_end - new_start < MIN_MOMENT_MS:
        new_start = max(0, new_end - MIN_MOMENT_MS)
    if peak_at < new_start:
        new_start = max(0, peak_at - LEAD_MIN_MS)
        new_end = min(segment_ms, new_start + MIN_MOMENT_MS)
    if peak_at >= new_end:
        new_end = min(segment_ms, max(peak_at + 3_000, new_start + MIN_MOMENT_MS))
        new_start = max(0, new_end - MIN_MOMENT_MS)
    return new_start, new_end


def _place_chain_window(start: int, peak_at: int, segment_ms: int) -> tuple[int, int]:
    """Put the last KO near the end so the earlier KOs stay in the minute.

    The model often clips the score banner ("Enchaînement de 5 KO") and the
    60s then show only the final kill. The banner is the payoff; the minute
    is every kill that fits before it, plus a short reaction after.
    """
    tail_end = min(segment_ms, peak_at + LEAD_TARGET_MS)
    chain_start = max(0, tail_end - MIN_MOMENT_MS)
    # Keep an opening the model already placed on the first KO when it is
    # earlier than this and the last KO still fits in the minute.
    new_start = min(start, chain_start)
    new_end = min(segment_ms, new_start + MIN_MOMENT_MS)
    if peak_at >= new_end:
        new_end = tail_end
        new_start = max(0, new_end - MIN_MOMENT_MS)
    if new_end - new_start < MIN_MOMENT_MS:
        new_end = min(segment_ms, new_start + MIN_MOMENT_MS)
    if new_end - new_start < MIN_MOMENT_MS:
        new_start = max(0, new_end - MIN_MOMENT_MS)
    return new_start, new_end


def restrain_score(score: float, payoff: Any) -> float | None:
    """Drop empty action. Cap a 0.85+ score that does not name a payoff.

    ``None`` means the moment must not be saved. Older agents omit ``payoff``;
    those perfect scores are pulled down to 0.6 so they are not auto-posted.
    """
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
    start, end = place_payoff_window(
        start,
        end,
        raw.get("peak_ms"),
        chain=is_chain_moment(str(raw.get("title") or ""), str(raw.get("description") or "")),
    )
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
    restrained = restrain_score(score, raw.get("payoff"))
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
