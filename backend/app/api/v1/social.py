"""Social OAuth connect / disconnect and clip publishing."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, status
from fastapi.responses import RedirectResponse

from app.api.deps import Ctx, CurrentPrincipal
from app.core import release
from app.core.errors import PermissionDeniedError
from app.models.enums import SocialPlatform
from app.schemas.api import (
    Message,
    SocialAccountList,
    SocialAccountOut,
    SocialAutoPublishRequest,
    SocialConnectOut,
    SocialPublicationList,
    SocialPublicationOut,
    SocialPublishRequest,
    SocialPublishResult,
)
from app.services import social as social_service
from app.tasks.queue import enqueue

router = APIRouter(tags=["social"])


def _account_out(item: social_service.SocialAccountRow) -> SocialAccountOut:
    return SocialAccountOut(
        id=item.id,
        platform=item.platform,
        status=item.status,
        display_name=item.display_name,
        connected_at=item.connected_at,
        auto_publish=item.auto_publish,
    )


@router.get("/social/accounts", response_model=SocialAccountList)
async def list_social_accounts(principal: CurrentPrincipal, ctx: Ctx) -> SocialAccountList:
    async with ctx.db.system_tx() as session:
        items = await social_service.list_accounts(session, principal.organization_id)
    return SocialAccountList(
        items=[_account_out(item) for item in items],
        oauth_available=release.SOCIAL_OAUTH_AVAILABLE,
        platforms=[p.value for p in SocialPlatform],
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
    if error or not code or not state:
        q = urlencode({"social": "error", "reason": error or "missing_code"})
        return RedirectResponse(f"{base}/settings?{q}", status_code=302)
    async with ctx.db.system_tx() as session:
        account = await social_service.complete_oauth(
            session, ctx.settings, code=code, state=state
        )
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
    async with ctx.db.system_tx() as session:
        pubs = await social_service.queue_publish(
            session,
            organization_id=principal.organization_id,
            clip_id=clip_id,
            platforms=body.platforms,
            scheduled_at=scheduled,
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
    return SocialPublishResult(
        queued=len(pubs),
        publication_ids=[p.id for p in pubs],
        message=message,
    )
