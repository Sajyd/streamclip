"""Clip library: list ready clips and issue short-lived download URLs."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.context import AppContext
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.models.clips import Clip, ClipVersion, SocialPublication, StorageAsset
from app.models.enums import AssetStatus, ClipStatus, ClipVersionStatus
from app.models.media import StreamSession
from app.services.auth import Principal


@dataclass(frozen=True)
class ClipPublication:
    platform: str
    status: str
    external_url: str | None
    last_error: str | None
    has_remote_post: bool


@dataclass(frozen=True)
class ClipRow:
    id: uuid.UUID
    title: str
    description: str
    status: str
    category: str
    score: Decimal
    start_ms: int
    end_ms: int
    duration_ms: int | None
    is_favorite: bool
    thumbnail_available: bool
    download_available: bool
    created_at: datetime
    stream_session_id: uuid.UUID | None
    error: str | None = None
    preview_key: str | None = None
    live_title: str | None = None
    publications: tuple[ClipPublication, ...] = ()


@dataclass(frozen=True)
class ClipLiveOption:
    id: uuid.UUID
    title: str
    started_at: datetime | None


async def list_clips(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    q: str | None = None,
    stream_session_id: uuid.UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    limit: int = 12,
    offset: int = 0,
    pin_id: uuid.UUID | None = None,
) -> tuple[list[ClipRow], int, list[ClipLiveOption]]:
    limit = max(1, min(limit, 24))
    offset = max(0, offset)
    filters = [Clip.organization_id == organization_id, Clip.deleted_at.is_(None)]
    needle = (q or "").strip()
    if needle:
        filters.append(Clip.title.ilike(f"%{needle.replace('%', '').replace('_', '')}%"))
    if stream_session_id is not None:
        filters.append(Clip.stream_session_id == stream_session_id)
    if created_from is not None:
        filters.append(Clip.created_at >= created_from)
    if created_to is not None:
        filters.append(Clip.created_at < created_to)
    total = int(
        (
            await session.execute(select(func.count()).select_from(Clip).where(*filters))
        ).scalar_one()
    )
    clips = list(
        (
            await session.execute(
                select(Clip)
                .where(*filters)
                .order_by(Clip.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
        ).scalars().all()
    )
    if pin_id is not None and all(clip.id != pin_id for clip in clips):
        pinned = await session.get(Clip, pin_id)
        if (
            pinned is not None
            and pinned.organization_id == organization_id
            and pinned.deleted_at is None
            and (stream_session_id is None or pinned.stream_session_id == stream_session_id)
        ):
            clips.insert(0, pinned)
    live_rows = (
        await session.execute(
            select(StreamSession)
            .join(Clip, Clip.stream_session_id == StreamSession.id)
            .where(Clip.organization_id == organization_id, Clip.deleted_at.is_(None))
            .order_by(StreamSession.started_at.desc().nulls_last())
            .limit(100)
        )
    ).scalars().unique().all()
    seen_lives: set[uuid.UUID] = set()
    live_options: list[ClipLiveOption] = []
    for row in live_rows:
        if row.id in seen_lives:
            continue
        seen_lives.add(row.id)
        live_options.append(
            ClipLiveOption(
                id=row.id,
                title=(row.title or "").strip() or "Live",
                started_at=row.started_at,
            )
        )
    if not clips:
        return [], total, live_options

    version_ids = [c.current_version_id for c in clips if c.current_version_id]
    versions: dict[uuid.UUID, ClipVersion] = {}
    if version_ids:
        for version in (
            await session.execute(select(ClipVersion).where(ClipVersion.id.in_(version_ids)))
        ).scalars():
            versions[version.id] = version

    asset_ids = [
        vid
        for version in versions.values()
        for vid in (version.video_asset_id, version.thumbnail_asset_id)
        if vid
    ]
    assets: dict[uuid.UUID, StorageAsset] = {}
    if asset_ids:
        for asset in (
            await session.execute(select(StorageAsset).where(StorageAsset.id.in_(asset_ids)))
        ).scalars():
            assets[asset.id] = asset

    session_ids = [clip.stream_session_id for clip in clips if clip.stream_session_id]
    live_titles: dict[uuid.UUID, str] = {}
    if session_ids:
        for row in (
            await session.execute(
                select(StreamSession.id, StreamSession.title).where(StreamSession.id.in_(session_ids))
            )
        ).all():
            live_titles[row.id] = (row.title or "").strip() or "Live"
    publications: dict[uuid.UUID, list[ClipPublication]] = {}
    for pub in (
        await session.execute(
            select(SocialPublication)
            .where(SocialPublication.clip_id.in_([clip.id for clip in clips]))
            .order_by(SocialPublication.created_at.desc())
        )
    ).scalars():
        if pub.clip_id is None:
            continue
        bucket = publications.setdefault(pub.clip_id, [])
        if any(item.platform == pub.platform.value for item in bucket):
            continue
        bucket.append(
            ClipPublication(
                platform=pub.platform.value,
                status=pub.status.value,
                external_url=pub.external_url,
                last_error=pub.last_error,
                has_remote_post=bool(pub.external_post_id or pub.external_url),
            )
        )

    rows: list[ClipRow] = []
    for clip in clips:
        version = versions.get(clip.current_version_id) if clip.current_version_id else None
        video = assets.get(version.video_asset_id) if version and version.video_asset_id else None
        thumb_id = version.thumbnail_asset_id if version else None
        thumb = assets.get(thumb_id) if thumb_id else None
        download_available = bool(
            clip.status is ClipStatus.READY
            and version is not None
            and version.status is ClipVersionStatus.READY
            and video is not None
            and video.status is AssetStatus.AVAILABLE
        )
        rows.append(
            ClipRow(
                id=clip.id,
                title=clip.title,
                description=clip.description,
                status=clip.status.value,
                category=clip.category.value,
                score=clip.score,
                start_ms=clip.start_ms,
                end_ms=clip.end_ms,
                duration_ms=version.duration_ms if version else (clip.end_ms - clip.start_ms),
                is_favorite=clip.is_favorite,
                thumbnail_available=bool(
                    thumb is not None and thumb.status is AssetStatus.AVAILABLE
                ),
                download_available=download_available,
                created_at=clip.created_at,
                stream_session_id=clip.stream_session_id,
                error=(
                    version.error_message
                    if version is not None and clip.status is ClipStatus.FAILED
                    else None
                ),
                preview_key=video.key if download_available and video is not None else None,
                live_title=live_titles.get(clip.stream_session_id) if clip.stream_session_id else None,
                publications=tuple(publications.get(clip.id, [])),
            )
        )
    return rows, total, live_options


async def download_url(ctx: AppContext, principal: Principal, clip_id: uuid.UUID) -> str:
    if ctx.storage is None:
        raise ServiceUnavailableError(
            "Le stockage des clips n'est pas disponible.", code="storage_unavailable"
        )
    async with ctx.db.tenant_tx(principal.tenant) as session:
        clip = (
            await session.execute(
                select(Clip).where(
                    Clip.id == clip_id,
                    Clip.organization_id == principal.organization_id,
                    Clip.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if clip is None or clip.current_version_id is None:
            raise NotFoundError("Clip introuvable.", code="clip_not_found")
        version = await session.get(ClipVersion, clip.current_version_id)
        if (
            version is None
            or version.video_asset_id is None
            or version.status is not ClipVersionStatus.READY
        ):
            raise NotFoundError(
                "Ce clip n'est pas encore prêt au téléchargement.",
                code="clip_not_ready",
            )
        asset = await session.get(StorageAsset, version.video_asset_id)
        if asset is None or asset.status is not AssetStatus.AVAILABLE:
            raise NotFoundError("Fichier vidéo introuvable.", code="clip_asset_missing")
        key = asset.key
        filename = f"{clip.title[:60].strip() or 'clip'}.mp4"

    return await ctx.storage.presigned_download_url(key, filename=filename)
