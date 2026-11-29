"""Clip library endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request

from app.api.deps import Ctx, CurrentPrincipal
from app.core.errors import AuthenticationError
from app.schemas.api import ClipList, ClipOut, Message, RenderCallbackRequest, UrlResponse
from app.services import clip_render
from app.services import clips as clips_service

router = APIRouter(tags=["clips"])


def _clip_out(row: clips_service.ClipRow) -> ClipOut:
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
    )


@router.get("/clips", response_model=ClipList)
async def list_clips(principal: CurrentPrincipal, ctx: Ctx) -> ClipList:
    async with ctx.db.tenant_tx(principal.tenant) as session:
        items = await clips_service.list_clips(session, principal.organization_id)
    return ClipList(items=[_clip_out(item) for item in items])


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
