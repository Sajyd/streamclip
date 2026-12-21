"""Service metadata, health probes and scheduled maintenance."""

from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, text

from app.api.deps import Ctx, require_cron_secret
from app.context import AppContext
from app.core import release
from app.core.errors import ServiceUnavailableError
from app.db.migrations import expected_revision
from app.schemas.api import Capabilities, DemoMediaResponse, MetaResponse
from app.security.passwords import MIN_PASSWORD_LENGTH
from app.services.ingest_nodes import ingest_api_url
from app.tasks.queue import enqueue, run_due_tasks

log = structlog.get_logger(__name__)
router = APIRouter(tags=["system"])

# Permanent marketing demos in the private media bucket (not under tmp/).
# Served via short-lived presigned URLs from GET /marketing/demo-media.
_DEMO_PREFIX = "tenants/00000000-0000-0000-0000-000000000001/marketing/landing"
_DEMO_STREAM_KEY = f"{_DEMO_PREFIX}/stream-web.mp4"
_DEMO_HIGHLIGHT_KEY = f"{_DEMO_PREFIX}/highlight-web.mp4"
_DEMO_URL_TTL_SECONDS = 3600


def capabilities(ctx: AppContext) -> Capabilities:
    """What this deployment can actually do. The web application uses it to
    hide features whose backing service is not configured, instead of
    offering buttons that would fail."""
    return Capabilities(
        registration_open=ctx.settings.registration_open,
        email_delivery=ctx.mailer.enabled,
        billing=ctx.stripe is not None,
        billing_test_mode=ctx.stripe is not None and not ctx.stripe.livemode,
        storage=ctx.storage is not None,
        live_processing=release.LIVE_PROCESSING_AVAILABLE,
        ingest_keys=release.INGEST_KEYS_AVAILABLE,
        ingest_online=ctx.settings.ingest_online,
        ingest_rtmp_url=ctx.settings.edge_rtmp_url if release.INGEST_KEYS_AVAILABLE else None,
        ingest_api_url=ingest_api_url(ctx.settings) if release.INGEST_KEYS_AVAILABLE else None,
        social_oauth=release.SOCIAL_OAUTH_AVAILABLE,
        google_login=ctx.settings.google_oauth_credentials() is not None,
    )


@router.get("/meta", response_model=MetaResponse)
async def meta(ctx: Ctx) -> MetaResponse:
    return MetaResponse(
        name=ctx.settings.app_name,
        environment=ctx.settings.environment,
        capabilities=capabilities(ctx),
        password_min_length=MIN_PASSWORD_LENGTH,
        terms_version=ctx.settings.terms_version,
    )


@router.get("/marketing/demo-media", response_model=DemoMediaResponse)
async def marketing_demo_media(ctx: Ctx) -> DemoMediaResponse:
    """Public before/after demo videos for the landing page."""
    if ctx.storage is None:
        raise ServiceUnavailableError("Object storage is not configured")
    stream_url, highlight_url = await _presigned_demo_urls(ctx)
    return DemoMediaResponse(stream_url=stream_url, highlight_url=highlight_url)


async def _presigned_demo_urls(ctx: AppContext) -> tuple[str, str]:
    assert ctx.storage is not None
    stream_url = await ctx.storage.presigned_download_url(
        _DEMO_STREAM_KEY, expires_seconds=_DEMO_URL_TTL_SECONDS
    )
    highlight_url = await ctx.storage.presigned_download_url(
        _DEMO_HIGHLIGHT_KEY, expires_seconds=_DEMO_URL_TTL_SECONDS
    )
    return stream_url, highlight_url


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process answers. No dependency is touched."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(ctx: Ctx, deep: bool = False) -> JSONResponse:
    """Readiness: database reachable and migrated to the revision this code
    expects. `?deep=true` also checks object storage."""
    checks: dict[str, Any] = {}
    try:
        async with ctx.db.system_tx() as session:
            revision = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one_or_none()
        expected = expected_revision()
        checks["database"] = "ok"
        checks["migrations"] = (
            "ok" if revision == expected else f"expected {expected}, found {revision}"
        )
    except Exception as exc:
        log.error("readiness_database_failed", exc_info=exc)
        checks["database"] = "unavailable"
    if deep and ctx.storage is not None:
        try:
            await ctx.storage.check()
            checks["storage"] = "ok"
        except Exception as exc:
            log.error("readiness_storage_failed", exc_info=exc)
            checks["storage"] = "unavailable"
    ready = all(value == "ok" for value in checks.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ready" if ready else "not_ready", "checks": checks},
    )


@router.get("/internal/cron/drain", dependencies=[Depends(require_cron_secret)])
async def cron_drain(request: Request, ctx: Ctx) -> dict[str, Any]:
    """Frequent drain for email/default work and soft-disconnect finalize.

    Live frames/ASR/Luna run on each org's EC2. `analysis` is drained only so
    leftover `analysis.transcribe` rows close instead of staying queued; the
    handler does not download video or call Luna.

    Also enqueues a lightweight watch-URL ping (no EC2) about every 5 minutes
    so spots start when a streamer goes live and stop when the live ends.
    """
    now = datetime.now(UTC)
    watch_bucket = now.strftime("%Y%m%d%H") + f"{now.minute // 5:02d}"
    # Commit the watch ping before social work. A publication query must not
    # roll back the poll or skip the drain — that left multi-live ensure tasks
    # queued while the dashboard already saw a channel on air.
    async with ctx.db.system_tx() as session:
        from app.services import asr_spot

        await asr_spot.reconcile(session, ctx.settings)
        await enqueue(
            session,
            "ingest.poll_watch_sources",
            {},
            queue="ingest",
            idempotency_key=f"poll-watch:{watch_bucket}",
        )
    try:
        async with ctx.db.system_tx() as session:
            from app.services import social as social_service

            due_pubs = await social_service.promote_due_publications(session)
            for pub in due_pubs:
                await enqueue(
                    session,
                    "social.publish",
                    {"publication_id": str(pub.id)},
                    queue="social",
                    organization_id=pub.organization_id,
                    idempotency_key=pub.idempotency_key,
                )
    except Exception:
        log.exception("cron_promote_publications_failed")
    summary = await run_due_tasks(
        ctx,
        worker=f"drain-{getattr(request.state, 'request_id', 'unknown')}",
        queues=["default", "ingest", "analysis", "social"],
        max_tasks=40,
        time_budget_seconds=50.0,
    )
    return {"status": "ok", "tasks": summary}


@router.get("/internal/cron/maintenance", dependencies=[Depends(require_cron_secret)])
async def cron_maintenance(request: Request, ctx: Ctx) -> dict[str, Any]:
    """Scheduled entry point: queue the daily housekeeping, then drain every
    due task (including retries left behind by earlier requests)."""
    from app.models.clips import SocialAccount
    from app.models.enums import SocialAccountStatus, SocialPlatform

    today = datetime.now(UTC).date().isoformat()
    async with ctx.db.system_tx() as session:
        await enqueue(
            session, "maintenance.cleanup", idempotency_key=f"maintenance.cleanup:{today}"
        )
        expiring = await session.scalars(
            select(SocialAccount).where(
                SocialAccount.platform == SocialPlatform.INSTAGRAM,
                SocialAccount.status == SocialAccountStatus.CONNECTED,
                SocialAccount.token_expires_at <= datetime.now(UTC) + timedelta(days=7),
                SocialAccount.token_expires_at > datetime.now(UTC),
            )
        )
        for account in expiring:
            await enqueue(
                session, "social.refresh_instagram", {"account_id": str(account.id)},
                queue="social", organization_id=account.organization_id,
                idempotency_key=f"instagram-refresh:{account.id}:{today}",
            )
    summary = await run_due_tasks(
        ctx,
        worker=f"cron-{getattr(request.state, 'request_id', 'unknown')}",
        queues=["default", "ingest", "analysis", "social"],
        max_tasks=200,
        time_budget_seconds=50.0,
    )
    return {"status": "ok", "tasks": summary}


@router.post("/internal/cron/repair-preview", dependencies=[Depends(require_cron_secret)])
async def cron_repair_preview(ctx: Ctx) -> dict[str, Any]:
    """Open SG :8080 and heal edge HLS only.

    Do not force-patch a random dedicated spot on every cron tick — that used to
    restart the analysis agent mid-live and kill the 5-min segment loop.
    Dedicated boxes are healed from playback proxy failures with their own id.
    """
    from app.services.preview_network import repair_preview_network

    result = repair_preview_network(
        ctx.settings, dedicated_instance_id=None, force=False
    )
    return {"status": "ok", "repair": result}
