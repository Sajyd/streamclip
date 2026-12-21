"""Ask Remotion Lambda to render one highlight into a vertical clip.

The API does not run Chrome. It starts the deployed function, then copies the
MP4 into the tenant bucket when Remotion's webhook arrives.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote, urlparse

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.context import AppContext
from app.core.config import Settings
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.core.ids import uuid7
from app.models.analysis import HighlightCandidate
from app.models.clips import Clip, ClipVersion, StorageAsset
from app.models.enums import (
    AssetKind,
    AssetStatus,
    CandidateStatus,
    ClipStatus,
    ClipVersionKind,
    ClipVersionStatus,
    EventCategory,
    NotificationSeverity,
)
from app.models.identity import OrganizationSettings
from app.models.media import StreamSession
from app.services.auth import Principal
from app.services.layout import layout_mode_for
from app.services.notifications import notify
from app.storage.s3 import tenant_key

log = structlog.get_logger(__name__)

COMPOSITION_ID = "ViralHighlight"
OUTPUT_CONTENT_TYPE = "video/mp4"
# Only block a second export while one is still in flight. Ready clips can be re-exported.
IN_FLIGHT_STATUSES = (ClipStatus.QUEUED, ClipStatus.RENDERING)
# Must match the deployed function. Remotion rejects a different version.
LAMBDA_VERSION = "4.0.314"
SERVE_URL = (
    "https://remotionlambda-eunorth1-r576im5dr8.s3.eu-north-1.amazonaws.com"
    "/sites/viral-highlight/index.html"
)
FUNCTION_NAME = "remotion-render-4-0-314-mem2048mb-disk2048mb-900sec"
# Highlights below this are kept for review and are not auto-rendered or posted.
AUTO_RENDER_MIN_SCORE = 0.75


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


def _num(raw: object, default: float, lo: float, hi: float) -> float:
    try:
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return min(hi, max(lo, value))


def saved_style_props(blob: object) -> dict[str, Any]:
    """Camel-case layout saved as the org default (camera + gameplay)."""
    if not isinstance(blob, dict) or not blob:
        return {}
    fonts = {"komika", "impact", "montserrat", "bebas", "system"}
    animations = {"none", "scale", "bounce", "fade"}
    positions = {"center", "top", "bottom"}
    font = blob.get("font")
    animation = blob.get("caption_animation")
    position = blob.get("caption_position")
    return {
        "font": font if font in fonts else "komika",
        "captionColor": blob.get("caption_color")
        if isinstance(blob.get("caption_color"), str)
        else "#FFFFFF",
        "highlightColor": blob.get("highlight_color")
        if isinstance(blob.get("highlight_color"), str)
        else "#FFE566",
        "captionAnimation": animation if animation in animations else "scale",
        "captionPosition": position if position in positions else "center",
        "gameplayFit": _fit(str(blob.get("gameplay_fit") or "")),
        "gameplayScale": _num(blob.get("gameplay_scale"), 1.0, 0.6, 1.8),
        "gameplayOffsetX": _num(blob.get("gameplay_offset_x"), 0.0, -40, 40),
        "gameplayOffsetY": _num(blob.get("gameplay_offset_y"), 0.0, -40, 40),
        "cameraScale": _num(blob.get("camera_scale"), 1.0, 0.6, 1.8),
        "cameraOffsetX": _num(blob.get("camera_offset_x"), 0.0, -40, 40),
        "cameraOffsetY": _num(blob.get("camera_offset_y"), 0.0, -40, 40),
    }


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


def lambda_ready(settings: Settings) -> bool:
    name = (settings.remotion_function_name or "").strip()
    site = (settings.remotion_serve_url or "").strip()
    return bool(name and site.startswith("http"))


def _props_payload(props: dict[str, Any]) -> dict[str, str]:
    encoded = json.dumps(props, ensure_ascii=False, separators=(", ", ": "))
    if len(encoded) > 200_000:
        raise RuntimeError("input props too large for an inline Lambda payload")
    return {"type": "payload", "payload": encoded}


def lambda_start_payload(
    settings: Settings,
    *,
    props: dict[str, Any],
    clip_id: uuid.UUID,
    version_id: uuid.UUID,
    output_key: str,
) -> dict[str, Any]:
    secret = settings.remotion_render_secret
    if secret is None:
        raise RuntimeError("REMOTION_RENDER_SECRET is required to sign the webhook")
    return {
        "type": "start",
        "version": LAMBDA_VERSION,
        "rendererFunctionName": None,
        "framesPerLambda": None,
        "composition": COMPOSITION_ID,
        "serveUrl": (settings.remotion_serve_url or "").strip(),
        "inputProps": _props_payload(props),
        "codec": "h264",
        "imageFormat": "jpeg",
        "crf": None,
        "envVariables": {},
        "pixelFormat": None,
        "proResProfile": None,
        "x264Preset": None,
        "jpegQuality": 80,
        "maxRetries": 1,
        "privacy": "no-acl",
        "logLevel": "info",
        "frameRange": None,
        # The MP4 is the user's clip. It is written into the app bucket and
        # kept there; Remotion must not expire it.
        "outName": {"bucketName": settings.s3_bucket, "key": output_key},
        "timeoutInMilliseconds": 30000,
        "chromiumOptions": {},
        "scale": 1,
        "everyNthFrame": 1,
        "numberOfGifLoops": None,
        "concurrencyPerLambda": 1,
        "downloadBehavior": {"type": "play-in-browser"},
        "muted": False,
        "overwrite": False,
        "audioBitrate": None,
        "videoBitrate": None,
        "encodingBufferSize": None,
        "encodingMaxRate": None,
        "webhook": {
            "url": f"{settings.public_app_url.rstrip('/')}/api/v1/clips/lambda-webhook",
            "secret": secret.get_secret_value(),
            "customData": {"clipId": str(clip_id), "versionId": str(version_id)},
        },
        "forceHeight": None,
        "forceWidth": None,
        "bucketName": None,
        "audioCodec": None,
        "offthreadVideoCacheSizeInBytes": None,
        "deleteAfter": None,
        "colorSpace": None,
        "preferLossless": False,
        "forcePathStyle": False,
        "metadata": None,
        "apiKey": None,
        "offthreadVideoThreads": None,
        "storageClass": None,
    }


def invoke_lambda(settings: Settings, payload: dict[str, Any]) -> dict[str, Any]:
    """Start a render. Returns when Lambda has accepted it, not when the MP4 exists."""
    from app.aws.session import boto3_session

    name = (settings.remotion_function_name or "").strip()
    client = boto3_session(settings).client("lambda", region_name=settings.remotion_aws_region)
    response = client.invoke(
        FunctionName=name,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )
    raw = response["Payload"].read()
    body = json.loads(raw.decode() or "{}")
    if response.get("FunctionError") or body.get("type") == "error":
        message = body.get("message") or body.get("errorMessage") or "lambda invoke failed"
        raise RuntimeError(str(message)[:500])
    if not body.get("renderId"):
        raise RuntimeError("lambda did not return a render id")
    return body


def parse_s3_https_url(url: str) -> tuple[str, str]:
    """`https://s3.<region>.amazonaws.com/<bucket>/<key>`."""
    parsed = urlparse(url)
    parts = [unquote(part) for part in parsed.path.split("/") if part]
    if parsed.scheme != "https" or len(parts) < 2 or not parsed.netloc.startswith("s3."):
        raise ValueError("unexpected remotion output url")
    return parts[0], "/".join(parts[1:])


async def copy_lambda_output(ctx: AppContext, url: str, output_key: str) -> int:
    """Copy the private render into the tenant clip key. Returns the size."""
    from app.aws.session import boto3_session

    source_bucket, source_key = parse_s3_https_url(url)
    client = boto3_session(ctx.settings).client("s3", region_name=ctx.settings.remotion_aws_region)
    await asyncio.to_thread(
        client.copy_object,
        Bucket=ctx.storage.bucket,
        Key=output_key,
        CopySource={"Bucket": source_bucket, "Key": source_key},
        ContentType=OUTPUT_CONTENT_TYPE,
        ServerSideEncryption="AES256",
        MetadataDirective="REPLACE",
    )
    head = await asyncio.to_thread(
        client.head_object, Bucket=ctx.storage.bucket, Key=output_key
    )
    return int(head["ContentLength"])


def webhook_signature_ok(secret: str, body: bytes, header: str) -> bool:
    digest = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
    expected = f"sha512={digest}"
    provided = (header or "").strip()
    return bool(provided) and hmac.compare_digest(expected, provided)


def render_secret_ok(ctx: AppContext, provided: str) -> bool:
    secret = ctx.settings.remotion_render_secret
    if secret is None or not provided:
        return False
    return hmac.compare_digest(provided, secret.get_secret_value())


async def _show_watermark(session: AsyncSession, organization_id: uuid.UUID) -> bool:
    from app.services.entitlements import watermark_required

    return await watermark_required(session, organization_id)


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


async def queue_auto_renders(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    highlight_ids: list[uuid.UUID],
) -> None:
    """Render new highlights with default style when any social platform is armed.

    Paid orgs only: free clips carry the watermark and stay manual.
    """
    if not highlight_ids:
        return
    from app.services.entitlements import watermark_required
    from app.tasks.queue import enqueue

    if await watermark_required(session, organization_id):
        return
    from app.models.media import StreamSession
    from app.services.ingest import session_slot
    from app.services.ingest_slots import effective_platforms

    settings_row = await session.get(OrganizationSettings, organization_id)
    profile = (settings_row.preference_profile if settings_row else None) or {}
    rows = (
        await session.scalars(
            select(HighlightCandidate).where(HighlightCandidate.id.in_(highlight_ids))
        )
    ).all()
    session_ids = [row.stream_session_id for row in rows if row.stream_session_id]
    streams: dict[uuid.UUID, StreamSession] = {}
    if session_ids:
        found = await session.scalars(
            select(StreamSession).where(StreamSession.id.in_(session_ids))
        )
        streams = {item.id: item for item in found}
    for row in rows:
        stream = streams.get(row.stream_session_id)
        slot_index = session_slot(stream) if stream is not None else 0
        platforms = set(effective_platforms(profile, slot_index))
        if not platforms.intersection({"youtube", "tiktok", "instagram"}):
            continue
        if float(row.score) + 1e-9 < AUTO_RENDER_MIN_SCORE:
            log.info(
                "auto_render_skipped",
                reason="score",
                highlight_id=str(row.id),
                score=float(row.score),
            )
            continue
        await enqueue(
            session,
            "clip.auto_render",
            {
                "highlight_id": str(row.id),
                "organization_id": str(organization_id),
            },
            queue="default",
            organization_id=organization_id,
            idempotency_key=f"auto-render:{row.id}",
        )


async def start_highlight_render(
    ctx: AppContext,
    principal: Principal,
    highlight_id: uuid.UUID,
    *,
    gameplay_fit: str | None = None,
    style_props: dict[str, Any] | None = None,
) -> RenderStart:
    settings = ctx.settings
    site = (settings.remotion_render_url or "").strip()
    secret = settings.remotion_render_secret
    use_lambda = lambda_ready(settings)
    if not use_lambda and (not site or secret is None):
        raise ServiceUnavailableError(
            "Le rendu n'est pas encore branché. Configurez le site Remotion.",
            code="render_unconfigured",
        )
    if use_lambda and secret is None:
        raise ServiceUnavailableError(
            "Le secret du webhook Remotion n'est pas configuré.",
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
        if existing is not None and existing.status in IN_FLIGHT_STATUSES:
            return RenderStart(clip_id=existing.id, status=existing.status.value, created=False)

        breakdown = candidate.score_breakdown or {}
        storage_key = str(breakdown.get("storage_key") or "")
        if not storage_key:
            raise NotFoundError("Extrait vidéo introuvable.", code="segment_not_found")
        verification = candidate.verification or {}
        camera = verification.get("camera") or {"detected": False, "x": 960, "y": 200}
        show_watermark = await _show_watermark(session, principal.organization_id)
        stream = await session.get(StreamSession, candidate.stream_session_id)
        org_settings = await session.get(OrganizationSettings, principal.organization_id)
        category = None
        if stream is not None and stream.content_category is not None:
            category = stream.content_category
        elif org_settings is not None and org_settings.content_category_override is not None:
            category = org_settings.content_category_override
        camera_detected = bool(camera.get("detected"))
        # Manual exports send their own style. Auto render / auto publish do not,
        # so they use the layout the org saved as default.
        if style_props is None and org_settings is not None:
            style_props = saved_style_props(org_settings.caption_style) or None
            if style_props is not None and gameplay_fit is None:
                fit = _fit(str(style_props.get("gameplayFit") or fit))
        layout_mode = str(
            style_props.get("layoutMode")
            if style_props and style_props.get("layoutMode")
            else layout_mode_for(category, camera_detected=camera_detected)
        )

        clip_id = uuid7()
        version_id = uuid7()
        output_key = tenant_key(
            principal.organization_id, "clips", str(clip_id), f"{version_id}.mp4"
        )
        relative_start = int(breakdown.get("relative_start_ms") or 0)
        relative_end = int(
            breakdown.get("relative_end_ms") or (candidate.end_ms - candidate.start_ms)
        )
        # Never schedule past EOF, and never render under a full minute.
        media_ms = int(breakdown.get("media_duration_ms") or 0)
        if media_ms > 0:
            relative_start = min(relative_start, max(0, media_ms - 60_000))
            relative_end = min(relative_end, media_ms)
        if relative_end - relative_start < 60_000 or (media_ms > 0 and media_ms < 60_000):
            raise NotFoundError(
                "Extrait trop court pour un highlight (60 secondes minimum).",
                code="segment_too_short",
            )
        relative_end = relative_start + 60_000
        style = dict(style_props or {})
        style.setdefault("gameplayFit", fit)
        input_props = {
            "relativeStartMs": relative_start,
            "relativeEndMs": relative_end,
            "words": list(breakdown.get("words") or []),
            "camera": {
                "detected": camera_detected,
                "x": int(camera.get("x") or 960),
                "y": int(camera.get("y") or 200),
            },
            "title": candidate.title,
            "layoutMode": layout_mode,
            "gameplayFit": style.get("gameplayFit") or fit,
            "showWatermark": show_watermark,
            "font": style.get("font") or "komika",
            "captionColor": style.get("captionColor") or "#FFFFFF",
            "highlightColor": style.get("highlightColor") or "#FFE566",
            "captionAnimation": style.get("captionAnimation") or "scale",
            "captionPosition": style.get("captionPosition") or "center",
            "gameplayScale": float(style.get("gameplayScale") or 1.0),
            "gameplayOffsetX": float(style.get("gameplayOffsetX") or 0.0),
            "gameplayOffsetY": float(style.get("gameplayOffsetY") or 0.0),
            "cameraScale": float(style.get("cameraScale") or 1.0),
            "cameraOffsetX": float(style.get("cameraOffsetX") or 0.0),
            "cameraOffsetY": float(style.get("cameraOffsetY") or 0.0),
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
        props = {**input_props, "src": source_url}
        if use_lambda:
            payload = lambda_start_payload(
                settings,
                props=props,
                clip_id=clip_id,
                version_id=version_id,
                output_key=output_key,
            )
            await asyncio.to_thread(invoke_lambda, settings, payload)
        else:
            upload_url = await ctx.storage.presigned_upload_url(
                output_key, content_type=OUTPUT_CONTENT_TYPE, expires_seconds=3600
            )
            payload = {
                "composition": COMPOSITION_ID,
                "clip_id": str(clip_id),
                "version_id": str(version_id),
                "input_props": props,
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


async def apply_lambda_webhook(ctx: AppContext, body: bytes, signature: str) -> None:
    """Remotion Lambda finished. Copy the MP4, then mark the clip ready or failed."""
    secret = ctx.settings.remotion_render_secret
    if secret is None or not webhook_signature_ok(secret.get_secret_value(), body, signature):
        from app.core.errors import AuthenticationError

        raise AuthenticationError("Signature de rendu invalide.", code="invalid_render_secret")
    payload = json.loads(body.decode() or "{}")
    custom = payload.get("customData") or {}
    clip_id = uuid.UUID(str(custom.get("clipId")))
    version_id = uuid.UUID(str(custom.get("versionId")))
    if payload.get("type") != "success":
        errors = payload.get("errors") or []
        message = "Rendu échoué."
        if errors and isinstance(errors[0], dict):
            message = str(errors[0].get("message") or message)
        await complete_render(
            ctx,
            clip_id=clip_id,
            version_id=version_id,
            status="failed",
            size_bytes=None,
            error=message,
        )
        return
    output_url = str(payload.get("outputFile") or payload.get("outputUrl") or "")
    async with ctx.db.system_tx() as session:
        version = await session.get(ClipVersion, version_id)
        if version is None or version.clip_id != clip_id:
            raise NotFoundError("Rendu introuvable.", code="render_not_found")
        output_key = str((version.render_settings or {}).get("storage_key") or "")
    if not output_key or not output_url:
        raise ServiceUnavailableError(
            "La vidéo rendue n'a pas d'adresse.", code="render_output_missing"
        )
    if ctx.storage is None:
        raise ServiceUnavailableError(
            "Le stockage des clips n'est pas disponible.", code="storage_unavailable"
        )
    # Remotion writes the MP4 straight to the tenant key and does not expire it.
    # A render that still landed in Remotion's own bucket is copied across.
    if await ctx.storage.object_exists(output_key):
        size = await ctx.storage.object_size(output_key)
    else:
        size = await copy_lambda_output(ctx, output_url, output_key)
    await complete_render(
        ctx,
        clip_id=clip_id,
        version_id=version_id,
        status="ready",
        size_bytes=size,
        error=None,
    )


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
        clip = await session.get(Clip, clip_id, with_for_update=True)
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
            await notify(
                session,
                organization_id=clip.organization_id,
                kind="clip.failed",
                severity=NotificationSeverity.ERROR,
                title="Échec du rendu",
                body=(clip.title or "Clip")[:200],
                data={
                    "clip_id": str(clip.id),
                    "highlight_id": str(clip.highlight_candidate_id)
                    if clip.highlight_candidate_id
                    else None,
                },
                dedupe_key=f"clip.failed:{clip.id}:{version.id}",
            )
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
        org_id = clip.organization_id
        ready_clip_id = clip.id
        highlight_id = clip.highlight_candidate_id
        clip_title = (clip.title or "Clip")[:200]
        await notify(
            session,
            organization_id=org_id,
            kind="clip.ready",
            severity=NotificationSeverity.SUCCESS,
            title="Clip prêt",
            body=clip_title,
            data={
                "clip_id": str(ready_clip_id),
                "highlight_id": str(highlight_id) if highlight_id else None,
            },
            dedupe_key=f"clip.ready:{ready_clip_id}",
        )

        # The render and the jobs it creates must commit together. A second
        # callback will see READY and skip creating another post.
        from app.services import social as social_service
        from app.tasks.queue import enqueue

        await session.flush()
        pubs = await social_service.maybe_queue_auto_publish(
            session, organization_id=org_id, clip_id=ready_clip_id
        )
        for pub in pubs:
            if pub.status.value != "queued":
                continue
            await enqueue(
                session,
                "social.publish",
                {"publication_id": str(pub.id)},
                queue="social",
                organization_id=org_id,
                idempotency_key=pub.idempotency_key,
            )
