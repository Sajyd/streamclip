"""Ask the Remotion site to render one highlight into a vertical clip.

The API does not run Chrome. It creates the Clip row, hands the composition
props to the deployed renderer, and marks the clip ready when that site
uploads the MP4 and calls back.
"""

from __future__ import annotations

import hmac
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.context import AppContext
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.core.ids import uuid7
from app.models.analysis import HighlightCandidate
from app.models.billing import Plan
from app.models.clips import Clip, ClipVersion, StorageAsset
from app.models.enums import (
    AssetKind,
    AssetStatus,
    CandidateStatus,
    ClipStatus,
    ClipVersionKind,
    ClipVersionStatus,
    EventCategory,
)
from app.services.auth import Principal
from app.services.entitlements import current_subscription
from app.storage.s3 import tenant_key

log = structlog.get_logger(__name__)

COMPOSITION_ID = "ViralHighlight"
OUTPUT_CONTENT_TYPE = "video/mp4"
ACTIVE_STATUSES = (ClipStatus.QUEUED, ClipStatus.RENDERING, ClipStatus.READY)


@dataclass(frozen=True, slots=True)
class RenderStart:
    clip_id: uuid.UUID
    status: str
    created: bool


def _category(raw: str) -> EventCategory:
    try:
        return EventCategory(raw)
    except ValueError:
        return EventCategory.OTHER


def _fit(raw: str | None) -> str:
    return "width" if raw == "width" else "height"


async def post_render_job(url: str, secret: str, payload: dict[str, Any]) -> None:
    """POST one job to the Remotion site. 200/202 means it accepted the work."""
    endpoint = url.rstrip("/") + "/renders"
    headers = {"X-Streamclip-Render-Secret": secret}
    if "ngrok" in endpoint:
        headers["ngrok-skip-browser-warning"] = "1"
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(endpoint, json=payload, headers=headers)
    if response.status_code not in (200, 202):
        detail = (response.text or "")[:300]
        raise RuntimeError(f"render_site_status={response.status_code} body={detail}")


def render_secret_ok(ctx: AppContext, provided: str) -> bool:
    secret = ctx.settings.remotion_render_secret
    if secret is None or not provided:
        return False
    return hmac.compare_digest(provided, secret.get_secret_value())


async def _show_watermark(session: AsyncSession, organization_id: uuid.UUID) -> bool:
    subscription = await current_subscription(session, organization_id)
    if subscription is None:
        return True
    plan = await session.get(Plan, subscription.plan_id)
    if plan is None:
        return True
    return plan.price_cents <= 0


async def _latest_clip(
    session: AsyncSession, organization_id: uuid.UUID, highlight_id: uuid.UUID
) -> Clip | None:
    return (
        await session.execute(
            select(Clip)
            .where(
                Clip.organization_id == organization_id,
                Clip.highlight_candidate_id == highlight_id,
                Clip.deleted_at.is_(None),
            )
            .order_by(Clip.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def start_highlight_render(
    ctx: AppContext,
    principal: Principal,
    highlight_id: uuid.UUID,
    *,
    gameplay_fit: str | None = None,
) -> RenderStart:
    settings = ctx.settings
    site = (settings.remotion_render_url or "").strip()
    secret = settings.remotion_render_secret
    if not site or secret is None:
        raise ServiceUnavailableError(
            "Le rendu n'est pas encore branché. Configurez le site Remotion.",
            code="render_unconfigured",
        )
    if ctx.storage is None:
        raise ServiceUnavailableError(
            "Le stockage des clips n'est pas disponible.", code="storage_unavailable"
        )

    fit = _fit(gameplay_fit)
    async with ctx.db.system_tx() as session:
        candidate = (
            await session.execute(
                select(HighlightCandidate).where(
                    HighlightCandidate.id == highlight_id,
                    HighlightCandidate.organization_id == principal.organization_id,
                    HighlightCandidate.status != CandidateStatus.SUPERSEDED,
                )
            )
        ).scalar_one_or_none()
        if candidate is None:
            raise NotFoundError("Highlight introuvable.", code="highlight_not_found")
        existing = await _latest_clip(session, principal.organization_id, highlight_id)
        if existing is not None and existing.status in ACTIVE_STATUSES:
            return RenderStart(clip_id=existing.id, status=existing.status.value, created=False)

        breakdown = candidate.score_breakdown or {}
        storage_key = str(breakdown.get("storage_key") or "")
        if not storage_key:
            raise NotFoundError("Extrait vidéo introuvable.", code="segment_not_found")
        verification = candidate.verification or {}
        camera = verification.get("camera") or {"detected": False, "x": 960, "y": 200}
        show_watermark = await _show_watermark(session, principal.organization_id)

        clip_id = uuid7()
        version_id = uuid7()
        output_key = tenant_key(
            principal.organization_id, "clips", str(clip_id), f"{version_id}.mp4"
        )
        relative_start = int(breakdown.get("relative_start_ms") or 0)
        relative_end = int(
            breakdown.get("relative_end_ms") or (candidate.end_ms - candidate.start_ms)
        )
        input_props = {
            "relativeStartMs": relative_start,
            "relativeEndMs": max(relative_start + 1000, relative_end),
            "words": list(breakdown.get("words") or []),
            "camera": {
                "detected": bool(camera.get("detected")),
                "x": int(camera.get("x") or 960),
                "y": int(camera.get("y") or 200),
            },
            "title": candidate.title,
            "gameplayFit": fit,
            "showWatermark": show_watermark,
        }
        clip = Clip(
            id=clip_id,
            organization_id=principal.organization_id,
            stream_session_id=candidate.stream_session_id,
            highlight_candidate_id=candidate.id,
            status=ClipStatus.RENDERING,
            category=_category(candidate.category.value),
            title=candidate.title,
            description=candidate.summary or "",
            start_ms=candidate.start_ms,
            end_ms=candidate.end_ms,
            score=candidate.score,
            score_breakdown=dict(breakdown),
        )
        version = ClipVersion(
            id=version_id,
            organization_id=principal.organization_id,
            clip_id=clip_id,
            version=1,
            kind=ClipVersionKind.AUTO,
            status=ClipVersionStatus.RENDERING,
            start_ms=candidate.start_ms,
            end_ms=candidate.end_ms,
            render_settings={
                "composition": COMPOSITION_ID,
                "storage_key": output_key,
                "input_props": input_props,
            },
            width=1080,
            height=1920,
            duration_ms=candidate.end_ms - candidate.start_ms,
        )
        session.add(clip)
        await session.flush()
        session.add(version)
        clip.current_version_id = version_id
        candidate.status = CandidateStatus.RENDERED
        await session.flush()

    callback = f"{settings.public_app_url.rstrip('/')}/api/v1/clips/render-callback"
    try:
        source_url = await ctx.storage.presigned_download_url(
            storage_key, expires_seconds=3600, filename="source.mp4"
        )
        upload_url = await ctx.storage.presigned_upload_url(
            output_key, content_type=OUTPUT_CONTENT_TYPE, expires_seconds=3600
        )
        payload = {
            "composition": COMPOSITION_ID,
            "clip_id": str(clip_id),
            "version_id": str(version_id),
            "input_props": {**input_props, "src": source_url},
            "upload_url": upload_url,
            "content_type": OUTPUT_CONTENT_TYPE,
            "callback_url": callback,
        }
        await post_render_job(site, secret.get_secret_value(), payload)
    except Exception as exc:
        log.warning("clip_render_rejected", clip_id=str(clip_id), error=str(exc)[:300])
        await _fail(ctx, clip_id, version_id, "Le site de rendu n'a pas accepté le clip.")
        raise ServiceUnavailableError(
            "Le site de rendu n'a pas accepté le clip. Réessayez dans un moment.",
            code="render_rejected",
        ) from exc
    log.info("clip_render_started", clip_id=str(clip_id), highlight_id=str(highlight_id))
    return RenderStart(clip_id=clip_id, status=ClipStatus.RENDERING.value, created=True)


async def _fail(ctx: AppContext, clip_id: uuid.UUID, version_id: uuid.UUID, message: str) -> None:
    async with ctx.db.system_tx() as session:
        clip = await session.get(Clip, clip_id)
        version = await session.get(ClipVersion, version_id)
        if clip is not None and clip.status is ClipStatus.RENDERING:
            clip.status = ClipStatus.FAILED
        if version is not None and version.status is ClipVersionStatus.RENDERING:
            version.status = ClipVersionStatus.FAILED
            version.error_code = "render_rejected"
            version.error_message = message[:1000]


async def complete_render(
    ctx: AppContext,
    *,
    clip_id: uuid.UUID,
    version_id: uuid.UUID,
    status: str,
    size_bytes: int | None,
    error: str | None,
) -> None:
    """Remotion site finished. Ready requires the MP4 to already be in storage."""
    if ctx.storage is None:
        raise ServiceUnavailableError(
            "Le stockage des clips n'est pas disponible.", code="storage_unavailable"
        )
    async with ctx.db.system_tx() as session:
        clip = await session.get(Clip, clip_id)
        version = await session.get(ClipVersion, version_id)
        if (
            clip is None
            or version is None
            or version.clip_id != clip.id
            or clip.current_version_id != version.id
        ):
            raise NotFoundError("Rendu introuvable.", code="render_not_found")
        if version.status is ClipVersionStatus.READY and status == "ready":
            return
        settings = version.render_settings or {}
        output_key = str(settings.get("storage_key") or "")
        if status != "ready":
            clip.status = ClipStatus.FAILED
            version.status = ClipVersionStatus.FAILED
            version.error_code = "render_failed"
            version.error_message = (error or "Rendu échoué.")[:1000]
            return
        if not output_key or not await ctx.storage.object_exists(output_key):
            raise ServiceUnavailableError(
                "La vidéo rendue n'est pas encore dans le stockage.",
                code="render_output_missing",
            )
        asset = StorageAsset(
            id=uuid7(),
            organization_id=clip.organization_id,
            kind=AssetKind.CLIP_VIDEO,
            status=AssetStatus.AVAILABLE,
            bucket=ctx.storage.bucket,
            key=output_key,
            content_type=OUTPUT_CONTENT_TYPE,
            size_bytes=size_bytes,
        )
        session.add(asset)
        await session.flush()
        version.video_asset_id = asset.id
        version.status = ClipVersionStatus.READY
        version.error_code = None
        version.error_message = None
        version.rendered_at = datetime.now(UTC)
        clip.status = ClipStatus.READY
