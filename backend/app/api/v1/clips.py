"""Clip library endpoints."""

from __future__ import annotations

import uuid

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Query, Request

from app.api.deps import Ctx, CurrentPrincipal
from app.core.errors import AuthenticationError
from app.schemas.api import (
    ClipList,
    ClipLiveOut,
    ClipOut,
    ClipPublicationOut,
    Message,
    RenderCallbackRequest,
    UrlResponse,
)
from app.services import clip_render
from app.services import clips as clips_service

router = APIRouter(tags=["clips"])


def _clip_out(row: clips_service.ClipRow, *, preview_url: str | None) -> ClipOut:
    return ClipOut(
        id=row.id,
        title=row.title,
        description=row.description,
        status=row.status,
        category=row.category,
        score=float(row.score),
        start_ms=row.start_ms,
        end_ms=row.end_ms,
        duration_ms=row.duration_ms,
        is_favorite=row.is_favorite,
        thumbnail_available=row.thumbnail_available,
        download_available=row.download_available,
        created_at=row.created_at,
        stream_session_id=row.stream_session_id,
        error=row.error,
        preview_url=preview_url,
        live_title=row.live_title,
        publications=[
            ClipPublicationOut(platform=platform, status=status, external_url=url)
            for platform, status, url in row.publications
        ],
    )


@router.get("/clips", response_model=ClipList)
async def list_clips(
    principal: CurrentPrincipal,
    ctx: Ctx,
    q: str | None = Query(default=None, max_length=120),
    live: uuid.UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = Query(default=12, ge=1, le=24),
    offset: int = Query(default=0, ge=0),
    clip: uuid.UUID | None = None,
) -> ClipList:
    def _aware(value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    start = _aware(date_from)
    end_day = _aware(date_to)
    end = end_day + timedelta(days=1) if end_day is not None else None
    async with ctx.db.tenant_tx(principal.tenant) as session:
        items, total, lives = await clips_service.list_clips(
            session,
            principal.organization_id,
            q=q,
            stream_session_id=live,
            created_from=start,
            created_to=end,
            limit=limit,
            offset=offset,
            pin_id=clip,
        )
    previews: dict[uuid.UUID, str] = {}
    if ctx.storage is not None:
        for item in items:
            if not item.preview_key:
                continue
            previews[item.id] = await ctx.storage.presigned_download_url(
                item.preview_key, expires_seconds=3600
            )
    next_offset = offset + len(items)
    return ClipList(
        items=[_clip_out(item, preview_url=previews.get(item.id)) for item in items],
        total=total,
        next_offset=next_offset if next_offset < total else None,
        lives=[
            ClipLiveOut(id=live_row.id, title=live_row.title, started_at=live_row.started_at)
            for live_row in lives
        ],
    )


@router.get("/clips/{clip_id}/download-url", response_model=UrlResponse)
async def clip_download_url(
    clip_id: uuid.UUID, principal: CurrentPrincipal, ctx: Ctx
) -> UrlResponse:
    return UrlResponse(url=await clips_service.download_url(ctx, principal, clip_id))


@router.post("/clips/lambda-webhook", response_model=Message)
async def lambda_webhook(request: Request, ctx: Ctx) -> Message:
    """Remotion Lambda reports success, error, or timeout. The body is signed."""
    raw = await request.body()
    await clip_render.apply_lambda_webhook(
        ctx, raw, request.headers.get("x-remotion-signature", "")
    )
    return Message(message="ok")


@router.post("/clips/render-callback", response_model=Message)
async def render_callback(
    body: RenderCallbackRequest, request: Request, ctx: Ctx
) -> Message:
    """Remotion site reports that the MP4 was uploaded (or that render failed)."""
    provided = request.headers.get("x-streamclip-render-secret", "")
    if not clip_render.render_secret_ok(ctx, provided):
        raise AuthenticationError("Secret de rendu invalide.", code="invalid_render_secret")
    await clip_render.complete_render(
        ctx,
        clip_id=body.clip_id,
        version_id=body.version_id,
        status=body.status,
        size_bytes=body.size_bytes,
        error=body.error,
    )
    return Message(message="ok")
