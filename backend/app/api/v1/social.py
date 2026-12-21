"""Social OAuth connect / disconnect and clip publishing."""

from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlencode

import httpx
import structlog
from fastapi import APIRouter, Query, Request, status
from fastapi.responses import PlainTextResponse, RedirectResponse, Response, StreamingResponse

from app.api.deps import Ctx, CurrentPrincipal
from app.core import release
from app.core.errors import AppError, NotFoundError, PermissionDeniedError, ServiceUnavailableError
from app.models.enums import SocialPlatform
from app.schemas.api import (
    Message,
    SocialAccountList,
    SocialAccountOut,
    SocialAutoPublishRequest,
    SocialConnectOut,
    TikTokCreatorOut,
    SocialPublicationList,
    SocialPublicationOut,
    SocialPublishRequest,
    SocialPublishResult,
)
from app.services import social as social_service
from app.tasks.queue import enqueue

router = APIRouter(tags=["social"])
log = structlog.get_logger(__name__)


def _meta_signature_ok(secret: str, body: bytes, header: str) -> bool:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    expected = f"sha256={digest}"
    provided = (header or "").strip()
    return bool(provided) and hmac.compare_digest(expected, provided)


@router.get("/social/instagram/webhook")
async def instagram_webhook_verify(
    ctx: Ctx,
    hub_mode: Annotated[str | None, Query(alias="hub.mode")] = None,
    hub_verify_token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    hub_challenge: Annotated[str | None, Query(alias="hub.challenge")] = None,
) -> PlainTextResponse:
    """Meta subscription handshake. The verify token is the secret created for this callback."""
    expected = ctx.settings.social_instagram_webhook_verify_token
    if expected is None or not hub_verify_token or hub_mode != "subscribe":
        raise PermissionDeniedError("Vérification du webhook Instagram refusée.", code="webhook_forbidden")
    if not hmac.compare_digest(hub_verify_token, expected.get_secret_value()):
        raise PermissionDeniedError("Vérification du webhook Instagram refusée.", code="webhook_forbidden")
    return PlainTextResponse(hub_challenge or "")


@router.post("/social/instagram/webhook", response_model=Message)
async def instagram_webhook(request: Request, ctx: Ctx) -> Message:
    """Instagram / Meta event delivery. Signed with the Meta app secret."""
    raw = await request.body()
    app_secret = ctx.settings.social_meta_app_secret
    if app_secret is None or not _meta_signature_ok(
        app_secret.get_secret_value(), raw, request.headers.get("x-hub-signature-256", "")
    ):
        raise PermissionDeniedError("Signature du webhook Instagram invalide.", code="webhook_forbidden")
    log.info("instagram_webhook_received", bytes=len(raw))
    return Message(message="ok")


def _account_out(item: social_service.SocialAccountRow) -> SocialAccountOut:
    return SocialAccountOut(
        id=item.id,
        platform=item.platform,
        status=item.status,
        display_name=item.display_name,
        connected_at=item.connected_at,
        auto_publish=item.auto_publish,
        last_error=item.last_error,
    )


@router.get("/social/accounts", response_model=SocialAccountList)
async def list_social_accounts(principal: CurrentPrincipal, ctx: Ctx) -> SocialAccountList:
    from app.services.entitlements import watermark_required

    async with ctx.db.system_tx() as session:
        items = await social_service.list_accounts(session, principal.organization_id)
        auto_publish_available = not await watermark_required(
            session, principal.organization_id
        )
    return SocialAccountList(
        items=[_account_out(item) for item in items],
        oauth_available=release.SOCIAL_OAUTH_AVAILABLE,
        platforms=[p.value for p in SocialPlatform],
        auto_publish_available=auto_publish_available,
    )


@router.post(
    "/social/accounts/{platform}/connect",
    response_model=SocialConnectOut,
    status_code=status.HTTP_200_OK,
)
async def start_social_connect(
    platform: str, principal: CurrentPrincipal, ctx: Ctx
) -> SocialConnectOut:
    if not principal.can_manage_organization:
        raise PermissionDeniedError(
            "Seul un administrateur peut connecter un réseau social.",
            code="insufficient_role",
        )
    plat = social_service.platform_or_raise(platform)
    async with ctx.db.system_tx() as session:
        started = await social_service.start_connect(
            session,
            ctx.settings,
            organization_id=principal.organization_id,
            user_id=principal.user_id,
            platform=plat,
        )
    return SocialConnectOut(authorize_url=started.authorize_url, platform=started.platform)


@router.get("/social/oauth/callback")
async def social_oauth_callback(
    ctx: Ctx,
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    base = ctx.settings.public_app_url.rstrip("/")
    def failed(reason_code: str, reason: str) -> RedirectResponse:
        query = {"social": "error", "reason_code": reason_code, "reason": reason}
        platform = social_service.callback_platform(ctx.settings, state)
        if platform:
            query["platform"] = platform
        return RedirectResponse(f"{base}/settings?{urlencode(query)}", status_code=302)

    if error or not code or not state:
        reason = "missing_code"
        if error:
            denied = {"access_denied", "user_denied", "user_cancelled"}
            reason = error if error in denied else "oauth_authorization_failed"
        return failed(reason, reason)
    try:
        async with ctx.db.system_tx() as session:
            account = await social_service.complete_oauth(
                session, ctx.settings, code=code, state=state
            )
    except AppError as exc:
        return failed(exc.code, exc.message)
    except (httpx.HTTPError, ValueError, KeyError):
        return failed("oauth_exchange_unavailable", "Connexion temporairement indisponible.")
    q = urlencode(
        {"social": "connected", "platform": account.platform.value, "account": str(account.id)}
    )
    return RedirectResponse(f"{base}/settings?{q}", status_code=302)


@router.delete("/social/accounts/{account_id}", response_model=Message)
async def disconnect_social_account(
    account_id: uuid.UUID, principal: CurrentPrincipal, ctx: Ctx
) -> Message:
    if not principal.can_manage_organization:
        raise PermissionDeniedError(
            "Seul un administrateur peut déconnecter un réseau social.",
            code="insufficient_role",
        )
    async with ctx.db.system_tx() as session:
        await social_service.disconnect(
            session, organization_id=principal.organization_id, account_id=account_id
        )
    return Message(message="Compte social déconnecté.")


@router.put("/social/auto-publish", response_model=Message)
async def update_auto_publish(
    body: SocialAutoPublishRequest, principal: CurrentPrincipal, ctx: Ctx
) -> Message:
    if not principal.can_manage_organization:
        raise PermissionDeniedError(
            "Seul un administrateur peut modifier la publication automatique.",
            code="insufficient_role",
        )
    async with ctx.db.system_tx() as session:
        platforms = await social_service.set_auto_publish(
            session,
            organization_id=principal.organization_id,
            platforms=body.platforms,
        )
    return Message(message=f"Publication auto : {', '.join(platforms) or 'désactivée'}.")


@router.get("/social/publications", response_model=SocialPublicationList)
async def list_social_publications(
    principal: CurrentPrincipal,
    ctx: Ctx,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> SocialPublicationList:
    async with ctx.db.system_tx() as session:
        items, total = await social_service.list_publications(
            session, principal.organization_id, limit=limit, offset=offset
        )
    next_offset = offset + limit if offset + limit < total else None
    return SocialPublicationList(
        items=[
            SocialPublicationOut(
                id=item.id,
                clip_id=item.clip_id,
                platform=item.platform,
                status=item.status,
                title=item.title,
                description=item.description,
                scheduled_at=item.scheduled_at,
                published_at=item.published_at,
                external_url=item.external_url,
                last_error=item.last_error,
                has_remote_post=item.has_remote_post,
                created_at=item.created_at,
            )
            for item in items
        ],
        total=total,
        next_offset=next_offset,
    )


@router.delete("/social/publications/{publication_id}", response_model=Message)
async def cancel_social_publication(
    publication_id: uuid.UUID, principal: CurrentPrincipal, ctx: Ctx
) -> Message:
    async with ctx.db.system_tx() as session:
        await social_service.cancel_publication(
            session,
            organization_id=principal.organization_id,
            publication_id=publication_id,
        )
    return Message(message="Publication annulée.")


@router.get("/social/tiktok/creator", response_model=TikTokCreatorOut)
async def tiktok_creator(
    principal: CurrentPrincipal,
    ctx: Ctx,
    clip_id: uuid.UUID = Query(...),
) -> TikTokCreatorOut:
    social_service.require_oauth_open()
    composer = await social_service.tiktok_composer(
        ctx, organization_id=principal.organization_id, clip_id=clip_id
    )
    return TikTokCreatorOut(
        nickname=composer.nickname,
        username=composer.username,
        avatar_url=composer.avatar_url,
        privacy_level_options=composer.privacy_level_options,
        comment_disabled=composer.comment_disabled,
        duet_disabled=composer.duet_disabled,
        stitch_disabled=composer.stitch_disabled,
        max_video_post_duration_sec=composer.max_video_post_duration_sec,
        can_post=composer.can_post,
        block_reason=composer.block_reason,
        video_duration_sec=composer.video_duration_sec,
        duration_exceeds_max=composer.duration_exceeds_max,
        watermarked=composer.watermarked,
        preview_url=composer.preview_url,
        highlight_id=composer.highlight_id,
    )


@router.head("/social/pull/{token:path}")
@router.get("/social/pull/{token:path}")
async def social_media_pull(token: str, ctx: Ctx, request: Request) -> Response:
    """Unsigned-for-TikTok fetch of a clip we host. The token is the credential."""
    key = social_service.parse_pull_token(ctx.settings, token)
    if ctx.storage is None:
        raise ServiceUnavailableError(
            "Le stockage des clips n'est pas disponible.", code="storage_unavailable"
        )
    try:
        if request.method == "HEAD":
            size = await ctx.storage.object_size(key)
            return Response(media_type="video/mp4", headers={"Content-Length": str(size)})
        data = await ctx.storage.get_object(key)
    except Exception as exc:
        raise NotFoundError("Vidéo introuvable.", code="pull_not_found") from exc
    # Stream the response on our verified domain without redirecting to S3.
    chunk = 256 * 1024
    return StreamingResponse(
        (data[i : i + chunk] for i in range(0, len(data), chunk)),
        media_type="video/mp4",
        headers={"Content-Length": str(len(data)), "Cache-Control": "private, no-store"},
    )


@router.post("/clips/{clip_id}/publish", response_model=SocialPublishResult)
async def publish_clip(
    clip_id: uuid.UUID,
    body: SocialPublishRequest,
    principal: CurrentPrincipal,
    ctx: Ctx,
) -> SocialPublishResult:
    social_service.require_oauth_open()
    scheduled = body.scheduled_at
    if scheduled is not None and scheduled.tzinfo is None:
        scheduled = scheduled.replace(tzinfo=UTC)
    tiktok_title: str | None = None
    tiktok_options: dict | None = None
    if body.platforms and "tiktok" in body.platforms:
        if body.tiktok is None:
            raise AppError(
                "La publication TikTok exige le formulaire de consentement.",
                code="tiktok_form_required",
                status_code=400,
            )
        tiktok_title, tiktok_options = await social_service.approve_tiktok_post(
            ctx,
            organization_id=principal.organization_id,
            clip_id=clip_id,
            options=body.tiktok.model_dump(),
        )
    async with ctx.db.system_tx() as session:
        pubs = await social_service.queue_publish(
            session,
            organization_id=principal.organization_id,
            clip_id=clip_id,
            platforms=body.platforms,
            scheduled_at=scheduled,
            title=tiktok_title,
            tiktok_options=tiktok_options,
        )
        now = datetime.now(UTC)
        for pub in pubs:
            if pub.status.value != "queued":
                continue
            run_at = pub.scheduled_at if pub.scheduled_at and pub.scheduled_at > now else None
            await enqueue(
                session,
                "social.publish",
                {"publication_id": str(pub.id)},
                queue="social",
                organization_id=principal.organization_id,
                idempotency_key=pub.idempotency_key,
                run_at=run_at,
            )
    scheduled_count = sum(1 for p in pubs if p.status.value == "scheduled")
    queued_count = len(pubs) - scheduled_count
    if scheduled_count and not queued_count:
        message = f"{scheduled_count} publication(s) programmée(s)."
    elif scheduled_count:
        message = f"{queued_count} en file, {scheduled_count} programmée(s)."
    else:
        message = f"{queued_count} publication(s) en file."
    if any(pub.platform.value == "tiktok" for pub in pubs):
        message += (
            " TikTok peut mettre quelques minutes à traiter la vidéo "
            "avant qu'elle apparaisse sur le profil."
        )
    return SocialPublishResult(
        queued=len(pubs),
        publication_ids=[p.id for p in pubs],
        message=message,
    )
