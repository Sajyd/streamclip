"""List viral highlight candidates for the Remotion player."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.context import AppContext
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.models.analysis import HighlightCandidate
from app.models.clips import Clip, ClipVersion, StorageAsset
from app.models.enums import AssetStatus, CandidateStatus, ClipStatus, ClipVersionStatus
from app.models.identity import OrganizationSettings
from app.models.media import StreamSession
from app.services.auth import Principal
from app.services.layout import layout_mode_for

SortKey = Literal["date", "score", "live"]
SortOrder = Literal["asc", "desc"]


@dataclass(frozen=True)
class HighlightRow:
    id: uuid.UUID
    stream_session_id: uuid.UUID
    title: str
    description: str
    category: str
    score: Decimal
    start_ms: int
    end_ms: int
    relative_start_ms: int
    relative_end_ms: int
    segment_sequence: int
    storage_key: str | None
    hashtags: list[str]
    words: list[dict[str, Any]]
    camera: dict[str, Any]
    created_at: datetime
    live_title: str | None = None
    clip_id: uuid.UUID | None = None
    clip_status: str | None = None
    triggers: tuple[str, ...] = ()
    content_category: str | None = None
    layout_mode: str = "full"


@dataclass(frozen=True)
class HighlightPage:
    items: list[HighlightRow]
    next_offset: int | None
    total: int


def _row(
    candidate: HighlightCandidate,
    *,
    live_title: str | None = None,
    content_category: str | None = None,
) -> HighlightRow:
    breakdown = candidate.score_breakdown or {}
    verification = candidate.verification or {}
    camera = verification.get("camera") or {"detected": False, "x": 960, "y": 200}
    detected = bool(camera.get("detected"))
    return HighlightRow(
        id=candidate.id,
        stream_session_id=candidate.stream_session_id,
        title=candidate.title,
        description=candidate.summary,
        category=candidate.category.value,
        score=candidate.score,
        start_ms=candidate.start_ms,
        end_ms=candidate.end_ms,
        relative_start_ms=int(breakdown.get("relative_start_ms") or 0),
        relative_end_ms=int(
            breakdown.get("relative_end_ms") or (candidate.end_ms - candidate.start_ms)
        ),
        segment_sequence=int(breakdown.get("segment_sequence") or 0),
        storage_key=breakdown.get("storage_key"),
        hashtags=list(breakdown.get("hashtags") or []),
        words=list(breakdown.get("words") or []),
        camera={
            "detected": detected,
            "x": int(camera.get("x") or 960),
            "y": int(camera.get("y") or 200),
        },
        created_at=candidate.created_at,
        live_title=live_title,
        triggers=tuple(
            item
            for item in (breakdown.get("triggers") or [])
            if item in ("chat", "audio", "video")
        ),
        content_category=content_category,
        layout_mode=layout_mode_for(content_category, camera_detected=detected),
    )


async def _attach_clips(
    session: AsyncSession, organization_id: uuid.UUID, rows: list[HighlightRow]
) -> list[HighlightRow]:
    if not rows:
        return rows
    clips = (
        await session.execute(
            select(Clip)
            .where(
                Clip.organization_id == organization_id,
                Clip.highlight_candidate_id.in_([row.id for row in rows]),
                Clip.deleted_at.is_(None),
            )
            .order_by(Clip.created_at.desc())
        )
    ).scalars()
    # Newest clip drives the rendering badge. The link target is the newest
    # clip that actually finished rendering, when several exist.
    latest: dict[uuid.UUID, Clip] = {}
    latest_ready: dict[uuid.UUID, Clip] = {}
    for clip in clips:
        highlight_id = clip.highlight_candidate_id
        if highlight_id is None:
            continue
        if highlight_id not in latest:
            latest[highlight_id] = clip
        if clip.status is ClipStatus.READY and highlight_id not in latest_ready:
            latest_ready[highlight_id] = clip
    return [
        replace(
            row,
            clip_id=latest_ready[row.id].id if row.id in latest_ready else None,
            clip_status=latest[row.id].status.value if row.id in latest else None,
        )
        for row in rows
    ]


def _escape_like(value: str) -> str:
    return value.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def list_highlights(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    stream_session_id: uuid.UUID | None = None,
    q: str | None = None,
    sort: SortKey = "date",
    order: SortOrder = "desc",
    limit: int = 12,
    offset: int = 0,
) -> HighlightPage:
    limit = max(1, min(limit, 50))
    offset = max(0, offset)

    filters = [
        HighlightCandidate.organization_id == organization_id,
        HighlightCandidate.status != CandidateStatus.SUPERSEDED,
    ]
    if stream_session_id is not None:
        filters.append(HighlightCandidate.stream_session_id == stream_session_id)
    if q:
        pattern = f"%{_escape_like(q.strip())}%"
        filters.append(
            or_(
                func.lower(HighlightCandidate.title).like(pattern, escape="\\"),
                func.lower(HighlightCandidate.summary).like(pattern, escape="\\"),
            )
        )

    descending = order != "asc"
    if sort == "score":
        primary = HighlightCandidate.score.desc() if descending else HighlightCandidate.score.asc()
    elif sort == "live":
        primary = (
            func.coalesce(StreamSession.title, "").desc()
            if descending
            else func.coalesce(StreamSession.title, "").asc()
        )
    else:
        primary = (
            HighlightCandidate.created_at.desc()
            if descending
            else HighlightCandidate.created_at.asc()
        )

    org_settings = await session.get(OrganizationSettings, organization_id)
    override = (
        org_settings.content_category_override.value
        if org_settings is not None and org_settings.content_category_override is not None
        else None
    )
    base = (
        select(HighlightCandidate, StreamSession.title, StreamSession.content_category)
        .outerjoin(StreamSession, StreamSession.id == HighlightCandidate.stream_session_id)
        .where(*filters)
    )
    total = int(
        (
            await session.execute(
                select(func.count())
                .select_from(HighlightCandidate)
                .outerjoin(StreamSession, StreamSession.id == HighlightCandidate.stream_session_id)
                .where(*filters)
            )
        ).scalar_one()
    )
    rows = (
        await session.execute(
            base.order_by(primary, HighlightCandidate.id.desc()).offset(offset).limit(limit + 1)
        )
    ).all()
    page_rows = rows[:limit]
    items = await _attach_clips(
        session,
        organization_id,
        [
            _row(
                candidate,
                live_title=live_title,
                content_category=(
                    content_category.value if content_category is not None else override
                ),
            )
            for candidate, live_title, content_category in page_rows
        ],
    )
    next_offset = offset + limit if len(rows) > limit else None
    return HighlightPage(items=items, next_offset=next_offset, total=total)


async def get_highlight(
    session: AsyncSession, organization_id: uuid.UUID, highlight_id: uuid.UUID
) -> HighlightRow:
    org_settings = await session.get(OrganizationSettings, organization_id)
    override = (
        org_settings.content_category_override.value
        if org_settings is not None and org_settings.content_category_override is not None
        else None
    )
    row = (
        await session.execute(
            select(HighlightCandidate, StreamSession.title, StreamSession.content_category)
            .outerjoin(StreamSession, StreamSession.id == HighlightCandidate.stream_session_id)
            .where(
                HighlightCandidate.id == highlight_id,
                HighlightCandidate.organization_id == organization_id,
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Highlight introuvable.", code="highlight_not_found")
    candidate, live_title, content_category = row
    attached = await _attach_clips(
        session,
        organization_id,
        [
            _row(
                candidate,
                live_title=live_title,
                content_category=(
                    content_category.value if content_category is not None else override
                ),
            )
        ],
    )
    return attached[0]


async def _ready_clip_video_key(session: AsyncSession, clip_id: uuid.UUID) -> str | None:
    """Storage key of a finished render, so the preview can show that file's first frame."""
    clip = await session.get(Clip, clip_id)
    if clip is None or clip.current_version_id is None or clip.deleted_at is not None:
        return None
    version = await session.get(ClipVersion, clip.current_version_id)
    if (
        version is None
        or version.status is not ClipVersionStatus.READY
        or version.video_asset_id is None
    ):
        return None
    asset = await session.get(StorageAsset, version.video_asset_id)
    if asset is None or asset.status is not AssetStatus.AVAILABLE:
        return None
    return asset.key


async def segment_media_url(
    ctx: AppContext, principal: Principal, highlight_id: uuid.UUID
) -> str:
    if ctx.storage is None:
        raise ServiceUnavailableError("Stockage indisponible.", code="storage_unavailable")
    async with ctx.db.tenant_tx(principal.tenant) as session:
        row = await get_highlight(session, principal.organization_id, highlight_id)
        clip_key = (
            await _ready_clip_video_key(session, row.clip_id) if row.clip_id is not None else None
        )
    # A finished render is what the visitor exported. Its first frame is the preview.
    if clip_key is not None:
        return await ctx.storage.presigned_download_url(
            clip_key, expires_seconds=600, filename="clip.mp4"
        )
    if not row.storage_key:
        raise NotFoundError("Extrait vidéo introuvable.", code="segment_not_found")
    return await ctx.storage.presigned_download_url(
        row.storage_key, expires_seconds=600, filename=f"segment-{row.segment_sequence:04d}.mp4"
    )
