"""Viral highlight candidates for Remotion playback."""

from __future__ import annotations

import re
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Query

from app.api.deps import Ctx, CurrentPrincipal
from app.core.errors import NotFoundError
from app.models.identity import OrganizationSettings
from app.schemas.api import (
    HighlightDefaultStyleOut,
    HighlightList,
    HighlightOut,
    HighlightReactionOut,
    HighlightReactionRequest,
    HighlightRenderOut,
    HighlightRenderRequest,
    HighlightStyle,
    UrlResponse,
)
from app.services import clip_render
from app.services import highlights as highlights_service

router = APIRouter(tags=["highlights"])

_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _out(row: highlights_service.HighlightRow, *, include_words: bool = True) -> HighlightOut:
    return HighlightOut(
        id=row.id,
        stream_session_id=row.stream_session_id,
        title=row.title,
        description=row.description,
        category=row.category,
        score=float(row.score),
        start_ms=row.start_ms,
        end_ms=row.end_ms,
        relative_start_ms=row.relative_start_ms,
        relative_end_ms=row.relative_end_ms,
        segment_sequence=row.segment_sequence,
        hashtags=row.hashtags,
        words=row.words if include_words else [],
        camera=row.camera,
        media_available=bool(row.storage_key),
        created_at=row.created_at,
        live_title=row.live_title,
        clip_id=row.clip_id,
        clip_status=row.clip_status,
        triggers=list(row.triggers),
        content_category=row.content_category,
        layout_mode=row.layout_mode if row.layout_mode in ("dual", "focus", "full") else "full",
        reaction=row.reaction if row.reaction in ("like", "dislike") else None,
    )


def _style_props(style: HighlightStyle | None, gameplay_fit: str) -> dict[str, Any]:
    if style is None:
        return {
            "gameplayFit": "width" if gameplay_fit == "width" else "height",
            "font": "komika",
            "captionColor": "#FFFFFF",
            "highlightColor": "#FFE566",
            "captionAnimation": "scale",
            "captionPosition": "center",
            "gameplayScale": 1.0,
            "gameplayOffsetX": 0.0,
            "gameplayOffsetY": 0.0,
            "cameraScale": 1.0,
            "cameraOffsetX": 0.0,
            "cameraOffsetY": 0.0,
        }
    caption = style.caption_color if _HEX.match(style.caption_color) else "#FFFFFF"
    active = style.highlight_color if _HEX.match(style.highlight_color) else "#FFE566"
    fit = style.gameplay_fit if style.gameplay_fit in ("height", "width") else gameplay_fit
    return {
        "gameplayFit": "width" if fit == "width" else "height",
        "font": style.font,
        "captionColor": caption,
        "highlightColor": active,
        "captionAnimation": style.caption_animation,
        "captionPosition": style.caption_position,
        "gameplayScale": float(style.gameplay_scale),
        "gameplayOffsetX": float(style.gameplay_offset_x),
        "gameplayOffsetY": float(style.gameplay_offset_y),
        "cameraScale": float(style.camera_scale),
        "cameraOffsetX": float(style.camera_offset_x),
        "cameraOffsetY": float(style.camera_offset_y),
    }


@router.get("/highlights", response_model=HighlightList)
async def list_highlights(
    principal: CurrentPrincipal,
    ctx: Ctx,
    stream_session_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None, max_length=120),
    sort: Literal["date", "score", "live"] = Query(default="date"),
    order: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=12, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    summary: bool = Query(default=False),
) -> HighlightList:
    async with ctx.db.tenant_tx(principal.tenant) as session:
        page = await highlights_service.list_highlights(
            session,
            principal.organization_id,
            stream_session_id=stream_session_id,
            q=q,
            sort=sort,
            order=order,
            limit=limit,
            offset=offset,
        )
    return HighlightList(
        items=[_out(item, include_words=not summary) for item in page.items],
        next_offset=page.next_offset,
        total=page.total,
    )


@router.get("/highlights/default-style", response_model=HighlightDefaultStyleOut)
async def get_default_highlight_style(
    principal: CurrentPrincipal, ctx: Ctx
) -> HighlightDefaultStyleOut:
    async with ctx.db.tenant_tx(principal.tenant) as session:
        row = await session.get(OrganizationSettings, principal.organization_id)
    blob = row.caption_style if row is not None else {}
    if not isinstance(blob, dict) or not blob:
        return HighlightDefaultStyleOut(saved=False, style=HighlightStyle())
    return HighlightDefaultStyleOut(saved=True, style=HighlightStyle.model_validate(blob))


@router.put("/highlights/default-style", response_model=HighlightDefaultStyleOut)
async def save_default_highlight_style(
    body: HighlightStyle, principal: CurrentPrincipal, ctx: Ctx
) -> HighlightDefaultStyleOut:
    """Layout used by auto render and auto publish (camera and gameplay)."""
    async with ctx.db.tenant_tx(principal.tenant) as session:
        row = await session.get(OrganizationSettings, principal.organization_id)
        if row is None:
            raise NotFoundError("Réglages introuvables.", code="settings_not_found")
        row.caption_style = body.model_dump(mode="json")
    return HighlightDefaultStyleOut(saved=True, style=body)


@router.post("/highlights/{highlight_id}/reaction", response_model=HighlightReactionOut)
async def set_highlight_reaction(
    highlight_id: uuid.UUID,
    body: HighlightReactionRequest,
    principal: CurrentPrincipal,
    ctx: Ctx,
) -> HighlightReactionOut:
    """Like, dislike, or clear. The next highlight analysis reads this tenant's votes."""
    from app.services.highlight_taste import set_highlight_reaction as save_reaction

    async with ctx.db.system_tx() as session:
        reaction = await save_reaction(
            session,
            organization_id=principal.organization_id,
            highlight_id=highlight_id,
            reaction=body.reaction,
        )
    saved = reaction if reaction in ("like", "dislike") else None
    return HighlightReactionOut(id=highlight_id, reaction=saved)


@router.get("/highlights/{highlight_id}", response_model=HighlightOut)
async def get_highlight(
    highlight_id: uuid.UUID, principal: CurrentPrincipal, ctx: Ctx
) -> HighlightOut:
    async with ctx.db.tenant_tx(principal.tenant) as session:
        row = await highlights_service.get_highlight(
            session, principal.organization_id, highlight_id
        )
    return _out(row)


@router.get("/highlights/{highlight_id}/media-url", response_model=UrlResponse)
async def highlight_media_url(
    highlight_id: uuid.UUID, principal: CurrentPrincipal, ctx: Ctx
) -> UrlResponse:
    return UrlResponse(url=await highlights_service.segment_media_url(ctx, principal, highlight_id))


@router.post("/highlights/{highlight_id}/render", response_model=HighlightRenderOut)
async def render_highlight(
    highlight_id: uuid.UUID,
    body: HighlightRenderRequest,
    principal: CurrentPrincipal,
    ctx: Ctx,
) -> HighlightRenderOut:
    """Start a vertical export on the deployed Remotion site."""
    style_props = _style_props(body.style, body.gameplay_fit)
    started = await clip_render.start_highlight_render(
        ctx,
        principal,
        highlight_id,
        gameplay_fit=style_props["gameplayFit"],
        style_props=style_props,
    )
    message = (
        "Rendu lancé. Le clip apparaîtra dans Clips."
        if started.created
        else "Un rendu est déjà en cours pour ce highlight."
    )
    if started.status == "ready":
        message = "Ce highlight est déjà rendu. Retrouvez-le dans Clips."
    return HighlightRenderOut(
        clip_id=started.clip_id,
        status=started.status,
        created=started.created,
        message=message,
    )
