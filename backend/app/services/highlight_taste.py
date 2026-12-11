"""Turn this tenant's highlight likes and dislikes into the next analysis.

The signal stays on the highlight row and never leaves the organization.
A new window is scored against it before it is saved: liked categories rise,
and a category rejected twice with no like is left out. The in-process model
call also receives a short brief of those votes.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, replace

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.models.analysis import HighlightCandidate
from app.models.enums import CandidateStatus, EventCategory, HighlightReaction
from app.services.bedrock_luna import ViralMoment

_CATEGORY_VALUES = {item.value for item in EventCategory}
_TOKEN = re.compile(r"[a-z0-9àâäéèêëïîôùûüç]{4,}")
_SPACE = re.compile(r"\s+")
_MAX_SAMPLES = 24
_MAX_BRIEF = 800


@dataclass(frozen=True, slots=True)
class TasteSample:
    reaction: str
    category: str
    title: str


def norm_category(raw: str) -> str:
    key = (raw or "other").strip().lower().replace(" ", "_").replace("-", "_")
    return key if key in _CATEGORY_VALUES else "other"


def clean_title(title: str) -> str:
    text = _SPACE.sub(" ", title or "").strip()
    text = text.replace("«", "").replace("»", "")
    return text[:60]


def _tokens(title: str) -> set[str]:
    return set(_TOKEN.findall(clean_title(title).lower()))


def taste_brief(samples: list[TasteSample]) -> str:
    """French instructions prepended to the next Luna call. Empty when unused."""
    likes: list[TasteSample] = []
    dislikes: list[TasteSample] = []
    seen: set[tuple[str, str, str]] = set()
    for sample in samples:
        title = clean_title(sample.title)
        if not title:
            continue
        key = (sample.reaction, sample.category, title.lower())
        if key in seen:
            continue
        seen.add(key)
        bucket = likes if sample.reaction == HighlightReaction.LIKE.value else dislikes
        if len(bucket) < 6:
            bucket.append(TasteSample(sample.reaction, sample.category, title))
    if not likes and not dislikes:
        return ""
    lines = [
        "Goût de ce créateur, pour ce compte seulement.",
        "Propose le même genre de moments que ceux aimés.",
        "N'envoie pas le genre des moments refusés.",
        "Ce goût ne remplace pas les règles: sans action visuelle ni payoff, moments reste vide.",
    ]
    if likes:
        lines.append("Aimés: " + " | ".join(f"{item.category} «{item.title}»" for item in likes))
    if dislikes:
        lines.append(
            "Refusés: " + " | ".join(f"{item.category} «{item.title}»" for item in dislikes)
        )
    return "\n".join(lines)[:_MAX_BRIEF]


def _best_overlap(tokens: set[str], samples: list[TasteSample]) -> int:
    if not tokens:
        return 0
    return max((len(tokens & _tokens(sample.title)) for sample in samples), default=0)


def apply_taste(moments: list[ViralMoment], samples: list[TasteSample]) -> list[ViralMoment]:
    """Boost moments close to likes, cut or drop those close to dislikes.

    A category is dropped only after two dislikes and no like. One dislike
    lowers the score so the creator's minimum threshold can still filter it.
    """
    if not samples or not moments:
        return moments
    likes = [item for item in samples if item.reaction == HighlightReaction.LIKE.value]
    dislikes = [item for item in samples if item.reaction == HighlightReaction.DISLIKE.value]
    kept: list[ViralMoment] = []
    for moment in moments:
        category = norm_category(moment.category)
        like_n = sum(1 for item in likes if item.category == category)
        dislike_n = sum(1 for item in dislikes if item.category == category)
        if dislike_n >= 2 and like_n == 0:
            continue
        delta = 0.0
        if like_n > dislike_n and like_n > 0:
            delta += 0.06
        elif dislike_n > like_n and dislike_n > 0:
            delta -= 0.12
        tokens = _tokens(moment.title)
        liked_hit = _best_overlap(tokens, likes)
        disliked_hit = _best_overlap(tokens, dislikes)
        if liked_hit >= 2:
            delta += 0.04
        elif disliked_hit >= 2 and liked_hit == 0:
            delta -= 0.08
        if delta == 0.0:
            kept.append(moment)
            continue
        score = max(0.0, min(1.0, round(float(moment.score) + delta, 3)))
        kept.append(replace(moment, score=score, taste_delta=round(delta, 3)))
    return kept


async def load_taste_samples(
    session: AsyncSession, organization_id: uuid.UUID, *, limit: int = _MAX_SAMPLES
) -> list[TasteSample]:
    """Newest reactions first, including highlights a re-run has superseded."""
    rows = (
        await session.execute(
            select(
                HighlightCandidate.reaction,
                HighlightCandidate.category,
                HighlightCandidate.title,
            )
            .where(
                HighlightCandidate.organization_id == organization_id,
                HighlightCandidate.reaction.is_not(None),
            )
            .order_by(HighlightCandidate.updated_at.desc())
            .limit(limit)
        )
    ).all()
    samples: list[TasteSample] = []
    for reaction, category, title in rows:
        if reaction is None:
            continue
        samples.append(
            TasteSample(
                reaction=reaction.value,
                category=category.value,
                title=title,
            )
        )
    return samples


async def set_highlight_reaction(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    highlight_id: uuid.UUID,
    reaction: str | None,
) -> str | None:
    """Store like, dislike, or clear. Caller must already be in a system transaction."""
    row = await session.get(HighlightCandidate, highlight_id)
    if (
        row is None
        or row.organization_id != organization_id
        or row.status is CandidateStatus.SUPERSEDED
    ):
        raise NotFoundError("Highlight introuvable.", code="highlight_not_found")
    if reaction is None:
        row.reaction = None
    else:
        row.reaction = HighlightReaction(reaction)
    await session.flush()
    return None if row.reaction is None else row.reaction.value
