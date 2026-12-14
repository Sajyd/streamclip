"""Ingest keys, resolve→dedicated RTMP instance, and MediaMTX hooks."""

from __future__ import annotations

import asyncio
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import parse_qs

import structlog
from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select

from app.api.deps import Ctx, CurrentPrincipal, Meta, OptionalPrincipal
from app.core import release
from app.core.errors import (
    AppError,
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
)
from app.models.enums import (
    ActorType,
    AuditOutcome,
    IngestProtocol,
    StreamEndReason,
    StreamSessionStatus,
)
from app.models.identity import OrganizationSettings
from app.models.media import StreamKey, StreamSession
from app.schemas.api import (
    AsrSpotOut,
    AsrStatusIn,
    IngestAuthHookRequest,
    IngestEventHookOut,
    IngestEventHookRequest,
    IngestRelayTargetOut,
    IngestResolveOut,
    IngestResolveRequest,
    IngestSlotIn,
    IngestSlotOut,
    IngestSourceOut,
    IngestSourceUpdate,
    LivePlaybackOut,
    Message,
    SegmentAnalysisHookOut,
    SegmentAnalysisHookRequest,
    SegmentGateOut,
    SlotAutoPublishIn,
    StreamKeyIssueRequest,
    StreamKeyOut,
    StreamSessionList,
    StreamSessionOut,
    WatchSyncOut,
)
from app.services import asr_spot, ingest_nodes
from app.services import ingest as ingest_service
from app.services import playback as playback_service
from app.services.audit import RequestMeta, audit
from app.services.rtmp_resolve_page import render_resolve_page

log = structlog.get_logger(__name__)

_DIAG_STR = {
    "empty_reason": 80,
    "transcript_preview": 280,
    "frame_times_ms": 400,
    "raw_preview": 1200,
    "error": 400,
    "asr_error": 180,
    "asr_status": 32,
    "model": 128,
    "region": 32,
    "stop_reason": 64,
    "provider": 64,
}
_DIAG_INT = (
    "transcript_chars",
    "word_count",
    "frames",
    "raw_moments",
    "kept_moments",
    "dropped_count",
    "input_tokens",
    "output_tokens",
    "word_start_ms",
    "word_end_ms",
    "unique_frames",
    "audio_bytes",
)


def _clip_text(value: object, limit: int) -> str:
    return str(value or "").replace("\n", " ")[:limit]


def _segment_analysis_details(
    body: SegmentAnalysisHookRequest, moments: list[Any]
) -> dict[str, Any]:
    """Bounded trace written to the live pipeline log for one 5-min segment."""
    diag = body.diagnostics if isinstance(body.diagnostics, dict) else {}
    details: dict[str, Any] = {
        "sequence": body.sequence,
        "storage_key": body.storage_key,
        "size_bytes": body.size_bytes,
        "moments": len(moments),
        "highlights_written": len(moments),
        "frames": body.frames,
        "provider": body.provider,
        "model": body.model,
        "transcript_chars": len(body.transcript_text or ""),
        "word_count": len(body.transcript_words or []),
        "transcript_preview": _clip_text(body.transcript_text, 280),
    }
    if moments:
        details["moment_summaries"] = [
            {
                "title": _clip_text(getattr(m, "title", ""), 80),
                "score": getattr(m, "score", None),
                "start_ms": getattr(m, "start_ms", None),
                "end_ms": getattr(m, "end_ms", None),
                "category": getattr(m, "category", None),
            }
            for m in moments[:8]
        ]
    for key, limit in _DIAG_STR.items():
        if diag.get(key):
            details[key] = _clip_text(diag.get(key), limit)
    for key in _DIAG_INT:
        value = diag.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        details[key] = value
    dropped = diag.get("dropped")
    if isinstance(dropped, list) and dropped:
        details["dropped"] = [item for item in dropped[:8] if isinstance(item, dict)]
    if not (body.transcript_text or "").strip() and "asr_error" not in details:
        details["asr_error"] = "transcript_missing"
    if "empty_reason" not in details:
        if moments:
            details["result"] = "highlights_written"
        elif (body.provider or "").endswith("failed"):
            details["empty_reason"] = "luna_error"
        elif body.frames <= 0:
            details["empty_reason"] = "no_frames"
        elif not (body.transcript_text or "").strip():
            details["empty_reason"] = "model_returned_no_moments"
            details["transcript"] = "empty"
        else:
            details["empty_reason"] = "model_returned_no_moments"
    elif moments:
        details["result"] = "highlights_written"
    return details


def _hook_meta(request: Request) -> RequestMeta:
    return RequestMeta(
        ip=request.client.host if request.client else None,
        request_id=getattr(request.state, "request_id", None),
    )


def _pipeline_audit(
    session,
    action: str,
    *,
    organization_id,
    stream_id,
    request: Request,
    details: dict | None = None,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
) -> None:
    audit(
        session,
        action,
        actor_type=ActorType.INGEST_NODE,
        organization_id=organization_id,
        target_type="stream_session",
        target_id=stream_id,
        outcome=outcome,
        meta=_hook_meta(request),
        details=details or {},
    )


router = APIRouter(tags=["ingest"])
# Memorable public URL mounted at app root: GET /rtmp?key=…
public_router = APIRouter(tags=["ingest"])

_PROTOCOL_MAP = {
    "rtmp": IngestProtocol.RTMP,
    "rtmps": IngestProtocol.RTMPS,
    "srt": IngestProtocol.SRT,
}


def _require_ingest_keys() -> None:
    if not release.INGEST_KEYS_AVAILABLE:
        raise ServiceUnavailableError(
            "La gestion des clés d'ingestion n'est pas disponible.",
            code="ingest_keys_unavailable",
        )


async def _instance_rtmp_for_org(ctx: Ctx, organization_id) -> str | None:
    async with ctx.db.system_tx() as session:
        node = await ingest_nodes.preferred_ready_node(session, organization_id)
    if node is None or node.status.value != "ready" or not node.public_hostname:
        return None
    host = node.public_hostname
    if not host.endswith(".ingest.test") and not await asyncio.to_thread(
        ingest_nodes.rtmp_port_open, host
    ):
        return None
    return ingest_nodes.rtmp_url_for_host(host)


def _key_out(
    ctx: Ctx,
    key: StreamKey,
    *,
    clear_secret: str | None = None,
    instance_rtmp_url: str | None = None,
) -> StreamKeyOut:
    # Clear secret only right after create/rotate (show-once).
    # rtmps_url = this live's spot (rtmp://ip:1935/live), empty until it is up.
    endpoints = ingest_service.endpoints_for(
        ctx.settings,
        public_id=key.public_id,
        secret=clear_secret,
        instance_rtmp_url=instance_rtmp_url,
    )
    return StreamKeyOut(
        public_id=key.public_id,
        key_hint=key.key_hint,
        label=key.label,
        status=key.status.value,
        created_at=key.created_at,
        last_used_at=key.last_used_at,
        ingest_api_url=endpoints.ingest_api_url,
        rtmps_url=endpoints.rtmps_url,
        srt_url=endpoints.srt_url,
        stream_key=endpoints.stream_key,
        ingest_online=ctx.settings.ingest_online,
    )


def _session_out(stream: StreamSession) -> StreamSessionOut:
    return StreamSessionOut(
        id=stream.id,
        status=stream.status.value,
        end_reason=stream.end_reason.value if stream.end_reason else None,
        protocol=stream.protocol.value if stream.protocol else None,
        title=stream.title,
        started_at=stream.started_at,
        ended_at=stream.ended_at,
        media_duration_ms=stream.media_duration_ms,
        processed_ms=stream.processed_ms,
        clips_count=stream.clips_count,
        created_at=stream.created_at,
    )


def _require_hook_secret(request: Request, ctx: Ctx) -> None:
    secret = ctx.settings.ingest_hook_secret
    provided = request.headers.get("x-streamclip-ingest-secret", "")
    if not provided:
        # MediaMTX 1.11 has no authHTTPAdditionalHeaders; secret rides on the URL.
        provided = request.query_params.get("ingest_secret", "")
    if (
        secret is None
        or not provided
        or not hmac.compare_digest(provided, secret.get_secret_value())
    ):
        raise AuthenticationError("Authentification requise.", code="unauthenticated")


def _public_id_from_path(path: str) -> str | None:
    # Expected: live/{public_id} or live/{public_id}/{secret} (OBS stream key in path)
    parts = [p for p in path.strip("/").split("/") if p]
    if len(parts) >= 2 and parts[0] == "live" and parts[1] != "live":
        return parts[1]
    if len(parts) == 1 and parts[0] not in ("live", "all_others"):
        return parts[0]
    return None


def _secret_from_path(path: str) -> str | None:
    parts = [p for p in path.strip("/").split("/") if p]
    if len(parts) >= 3 and parts[0] == "live" and parts[2].startswith("sc_live_"):
        return parts[2]
    if len(parts) >= 2 and parts[1].startswith("sc_live_"):
        return parts[1]
    return None


def _secret_from_hook(body: IngestAuthHookRequest) -> str | None:
    # Password / user may be the bare secret or the full OBS key public_id/sc_live_…
    for raw in (body.password, body.user):
        if not raw:
            continue
        parsed = ingest_service.parse_obs_key(raw)
        if parsed:
            return parsed[1]
        if raw.startswith("sc_live_"):
            return raw
        return raw
    embedded = _secret_from_path(body.path)
    if embedded:
        return embedded
    if body.query:
        values = parse_qs(body.query.lstrip("?"))
        for key in ("pwd", "password", "secret", "key"):
            if values.get(key):
                candidate = values[key][0]
                parsed = ingest_service.parse_obs_key(candidate)
                return parsed[1] if parsed else candidate
    return None


def _public_id_from_hook(body: IngestAuthHookRequest) -> str | None:
    for raw in (body.password, body.user):
        if not raw:
            continue
        parsed = ingest_service.parse_obs_key(raw)
        if parsed:
            return parsed[0]
    return _public_id_from_path(body.path)


@router.get("/ingest/key", response_model=StreamKeyOut)
async def get_ingest_key(principal: CurrentPrincipal, ctx: Ctx) -> StreamKeyOut:
    _require_ingest_keys()
    async with ctx.db.system_tx() as session:
        key = await ingest_service.get_active_key(session, principal.organization_id)
    if key is None:
        raise NotFoundError("Aucune clé d'ingestion active.", code="stream_key_not_found")
    instance_rtmp = await _instance_rtmp_for_org(ctx, principal.organization_id)
    return _key_out(ctx, key, instance_rtmp_url=instance_rtmp)


def _plan_max_slots(plan_streams: int) -> int:
    from app.services.ingest_slots import SLOT_CAP

    return max(1, min(SLOT_CAP, int(plan_streams or 1)))


def _source_out(profile: dict, max_slots: int) -> IngestSourceOut:
    from app.services.ingest_slots import pad_slots, parse_auto_publish, read_slots
    from app.services.stream_source import DEFAULT_PLATFORM, PLATFORMS, slot_stream_url

    configured = read_slots(profile)
    # Show configured lives only (at least one empty row). Plan ceiling is max_slots.
    count = max(1, min(max_slots, len(configured) or 1))
    rows = pad_slots(configured, count)
    fallback = parse_auto_publish(profile.get("auto_publish_platforms"))
    return IngestSourceOut(
        slot_count=count,
        max_slots=max_slots,
        slots=[
            IngestSlotOut(
                mode=row["mode"] if row["mode"] in ("rtmp", "watch") else "watch",
                platform=(
                    row["platform"]
                    if row.get("platform") in PLATFORMS
                    else DEFAULT_PLATFORM
                ),
                channel=row["channel"],
                stream_url=row.get("stream_url") or slot_stream_url(row),
                channel_error=row["channel_error"],
                chat_error=row["chat_error"],
                auto_publish=parse_auto_publish(row["auto_publish"])
                if "auto_publish" in row
                else fallback,
            )
            for row in rows
        ],
    )


@router.get("/ingest/source", response_model=IngestSourceOut)
async def get_ingest_source(principal: CurrentPrincipal, ctx: Ctx) -> IngestSourceOut:
    from app.services import entitlements

    async with ctx.db.system_tx() as session:
        row = await session.get(OrganizationSettings, principal.organization_id)
        profile = dict((row.preference_profile if row else None) or {})
        ent = await entitlements.get_entitlement(session, principal.organization_id)
    return _source_out(profile, _plan_max_slots(ent.plan.max_concurrent_streams))


@router.put("/ingest/source", response_model=IngestSourceOut)
async def update_ingest_source(
    body: IngestSourceUpdate, principal: CurrentPrincipal, ctx: Ctx
) -> IngestSourceOut:
    from app.services import entitlements, ingest as ingest_service, twitch_channel
    from app.services.stream_source import normalize_slot

    if not principal.can_manage_organization:
        raise PermissionDeniedError(
            "Seul un administrateur de l'espace peut choisir la source du live.",
            code="insufficient_role",
        )
    incoming = list(body.slots)
    if not incoming:
        incoming = [
            IngestSlotIn(mode=body.mode, platform=body.platform, channel=body.channel)
        ]
    async with ctx.db.system_tx() as session:
        row = await session.get(OrganizationSettings, principal.organization_id)
        if row is None:
            raise NotFoundError("Organisation introuvable.", code="organization_not_found")
        ent = await entitlements.get_entitlement(session, principal.organization_id)
        max_slots = _plan_max_slots(ent.plan.max_concurrent_streams)
        if not (1 <= len(incoming) <= max_slots):
            raise AppError(
                f"Cette offre autorise entre 1 et {max_slots} live(s).",
                code="slot_count",
            )
        from app.services.ingest_slots import carry_auto_publish, format_auto_publish, read_slots

        previous_slots = read_slots(dict(row.preference_profile or {}))
        saved: list[dict[str, str]] = []
        for index, slot in enumerate(incoming):
            label = f"Live {index + 1}"
            if not (slot.channel or "").strip():
                raise AppError(
                    f"{label} : indiquez le nom du live ou l'URL.",
                    code="channel_required",
                )
            normalized = normalize_slot(
                mode=slot.mode, channel=slot.channel, platform=slot.platform
            )
            if normalized is None:
                raise AppError(
                    f"{label} : nom ou URL de live invalide "
                    "(Twitch, YouTube, Kick ou TikTok).",
                    code="invalid_channel",
                )
            chat_error = ""
            if normalized["platform"] == "twitch":
                channel_error, chat_error = twitch_channel.probe(normalized["channel"])
                if channel_error:
                    raise AppError(f"{label} : {channel_error}", code="channel_not_found")
            entry = {**normalized, "chat_error": chat_error}
            if slot.auto_publish is not None:
                entry["auto_publish"] = format_auto_publish(slot.auto_publish)
            else:
                # Same number of lives: the tab kept its place, even if the URL changed.
                # A removed live shifts the rest, so match the channel instead.
                same_count = len(incoming) == len(previous_slots)
                carried = (
                    previous_slots[index].get("auto_publish")
                    if same_count
                    and index < len(previous_slots)
                    and "auto_publish" in previous_slots[index]
                    else carry_auto_publish(previous_slots, index, normalized)
                )
                if carried is not None:
                    entry["auto_publish"] = str(carried)
            saved.append(entry)
        # Streamlink watch boots against live/{public_id}; ensure a key exists.
        watch_slots = [item for item in saved if item["mode"] == "watch"]
        if watch_slots:
            existing = await ingest_service.get_active_key(
                session, principal.organization_id
            )
            if existing is None:
                await ingest_service.create_or_rotate_key(
                    session,
                    organization_id=principal.organization_id,
                    user_id=principal.user_id,
                    label="Streamlink",
                )
        previous = dict(row.preference_profile or {})
        previous_watch = [
            (s.get("platform"), s.get("channel"), s.get("stream_url"), s.get("mode"))
            for s in read_slots(previous)
        ]
        next_watch = [
            (s.get("platform"), s.get("channel"), s.get("stream_url"), s.get("mode"))
            for s in saved
        ]
        url_changed = previous_watch != next_watch
        profile = previous
        from app.services.watch_poll import release_dropped_slots

        release_kicks = await release_dropped_slots(
            session,
            organization_id=principal.organization_id,
            profile=profile,
            previous=read_slots(previous),
            saved=saved,
        )
        profile["ingest_slots"] = saved
        # First slot stays on the old keys so a launch that has not been
        # updated still reads a channel.
        profile["ingest_mode"] = saved[0]["mode"]
        profile["ingest_platform"] = saved[0]["platform"]
        profile["twitch_channel"] = (
            saved[0]["channel"] if saved[0]["platform"] == "twitch" else ""
        )
        row.preference_profile = profile
        await session.flush()
        kicks: list[ingest_nodes.PublisherKick] = []
        if watch_slots:
            from app.services.watch_poll import sync_organization_watch

            # Ping without EC2. Boot the spot only when the platform is live;
            # otherwise the minute cron keeps watching the saved URL.
            result = await sync_organization_watch(
                session,
                ctx.settings,
                organization_id=principal.organization_id,
                force_probe=True,
                relaunch_if_starting=url_changed,
            )
            kicks = list(result.pop("_kicks", []) or [])
        kicks = [*release_kicks, *kicks]
    if kicks:
        ingest_nodes.kick_publishers(ctx.settings, kicks)
    return _source_out({"ingest_slots": saved}, max_slots)


@router.put("/ingest/slots/{index}/auto-publish", response_model=IngestSourceOut)
async def update_slot_auto_publish(
    index: int, body: SlotAutoPublishIn, principal: CurrentPrincipal, ctx: Ctx
) -> IngestSourceOut:
    """Arm YouTube, TikTok, or Instagram for one live only."""
    from app.services import entitlements
    from app.services.ingest_slots import format_auto_publish, read_slots

    if not principal.can_manage_organization:
        raise PermissionDeniedError(
            "Seul un administrateur de l'espace peut choisir la publication du live.",
            code="insufficient_role",
        )
    if index < 0:
        raise AppError("Live introuvable.", code="slot_index", status_code=400)
    async with ctx.db.system_tx() as session:
        row = await session.get(OrganizationSettings, principal.organization_id)
        if row is None:
            raise NotFoundError("Organisation introuvable.", code="organization_not_found")
        if body.platforms:
            from app.services.entitlements import watermark_required

            if await watermark_required(session, principal.organization_id):
                raise AppError(
                    "La publication automatique est réservée aux forfaits payants, "
                    "dont les clips n'ont pas de filigrane.",
                    code="auto_publish_paid_only",
                    status_code=403,
                )
        ent = await entitlements.get_entitlement(session, principal.organization_id)
        max_slots = _plan_max_slots(ent.plan.max_concurrent_streams)
        profile = dict(row.preference_profile or {})
        slots = read_slots(profile)
        if index >= len(slots):
            raise AppError("Live introuvable.", code="slot_index", status_code=400)
        raw = profile.get("ingest_slots")
        stored: list[dict[str, Any]] = []
        if isinstance(raw, list):
            stored = [dict(item) for item in raw if isinstance(item, dict)]
        if index >= len(stored):
            stored = [dict(item) for item in slots]
        current = dict(stored[index])
        current["auto_publish"] = format_auto_publish(body.platforms)
        stored[index] = current
        profile["ingest_slots"] = stored
        row.preference_profile = profile
        await session.flush()
    return _source_out(profile, max_slots)


@router.post("/ingest/watch-sync", response_model=WatchSyncOut)
async def watch_sync(principal: CurrentPrincipal, ctx: Ctx) -> WatchSyncOut:
    """Ping saved watch URLs (no EC2). Start the spot if live, stop if offline."""
    _require_ingest_keys()
    if not principal.can_manage_organization:
        raise PermissionDeniedError(
            "Seul un administrateur de l'espace peut synchroniser le live.",
            code="insufficient_role",
        )
    kicks: list[ingest_nodes.PublisherKick] = []
    async with ctx.db.system_tx() as session:
        from app.services.watch_poll import sync_organization_watch

        result = await sync_organization_watch(
            session,
            ctx.settings,
            organization_id=principal.organization_id,
            force_probe=True,
            relaunch_if_starting=False,
        )
        kicks = list(result.pop("_kicks", []) or [])
    ingest_nodes.kick_publishers(ctx.settings, kicks)
    live = result.get("live")
    status = str(result.get("status") or "idle")
    if live is True and status in {"starting", "already_live"}:
        message = (
            "Live détecté — démarrage du suivi."
            if status == "starting"
            else "Live déjà en cours."
        )
    elif live is False:
        message = (
            "Live terminé — suivi arrêté."
            if status == "stopped"
            else "Pas de live en cours. On revérifie automatiquement."
        )
    else:
        message = "Impossible de vérifier la plateforme pour le moment."
    log.info(
        "watch_sync_result",
        status=status,
        live=live if isinstance(live, bool) else None,
        code=result.get("code"),
        closed=result.get("closed"),
        organization_id=str(principal.organization_id),
    )
    return WatchSyncOut(live=live if isinstance(live, bool) else None, status=status, message=message)


@router.post(
    "/ingest/key",
    response_model=StreamKeyOut,
    status_code=status.HTTP_201_CREATED,
)
async def issue_ingest_key(
    body: StreamKeyIssueRequest,
    principal: CurrentPrincipal,
    ctx: Ctx,
    meta: Meta,
) -> StreamKeyOut:
    _require_ingest_keys()
    if not principal.can_manage_organization:
        raise PermissionDeniedError(
            "Seul un administrateur de l'espace peut créer une clé d'ingestion.",
            code="insufficient_role",
        )
    async with ctx.db.system_tx() as session:
        key, clear = await ingest_service.create_or_rotate_key(
            session,
            organization_id=principal.organization_id,
            user_id=principal.user_id,
            label=body.label,
            meta=meta,
        )
    instance_rtmp = await _instance_rtmp_for_org(ctx, principal.organization_id)
    return _key_out(ctx, key, clear_secret=clear, instance_rtmp_url=instance_rtmp)


@public_router.get("/rtmp", response_model=None)
async def rtmp_resolve(
    request: Request,
    ctx: Ctx,
    key: Annotated[str, Query(min_length=16, max_length=256, description="Stream key")],
    redirect: Annotated[bool, Query()] = False,
) -> Response:
    """Memorable resolve: secret → quota → start unique spot → RTMP dédié.

    Browsers get an HTML page (auto-refresh while starting). OBS cannot use
    this HTTP URL as Server — after ready, copy the shown rtmp:// host.
    Pass redirect=1 for a 302 to rtmp:// when ready.
    """
    wants_html = "text/html" in (request.headers.get("accept") or "").lower()
    return await _resolve(
        ctx,
        stream_key=key,
        organization_id=None,
        redirect=redirect,
        html=wants_html and not redirect,
    )


@router.post("/ingest/resolve", response_model=None)
async def resolve_ingest_post(
    ctx: Ctx,
    principal: OptionalPrincipal,
    body: IngestResolveRequest | None = None,
) -> Response:
    """Dashboard helper: start the logged-in org's spot (JSON, no redirect)."""
    from app.services.auth import Principal

    org_id = principal.organization_id if isinstance(principal, Principal) else None
    stream_key = body.stream_key if body else None
    new_server = bool(body.new_server) if body else False
    return await _resolve(
        ctx,
        stream_key=stream_key,
        organization_id=org_id,
        redirect=False,
        new_server=new_server,
    )


@router.get("/ingest/resolve", response_model=None)
async def resolve_ingest_get(
    ctx: Ctx,
    key: Annotated[str | None, Query(min_length=16, max_length=256)] = None,
    stream_key: Annotated[str | None, Query(min_length=16, max_length=256)] = None,
) -> Response:
    """Alias of GET /rtmp (prefer /rtmp)."""
    secret = key or stream_key
    if not secret:
        raise AuthenticationError("Paramètre key requis.", code="unauthenticated")
    return await _resolve(ctx, stream_key=secret, organization_id=None, redirect=True)


async def _resolve(
    ctx: Ctx,
    *,
    stream_key: str | None,
    organization_id,
    redirect: bool,
    html: bool = False,
    new_server: bool = False,
) -> Response:
    _require_ingest_keys()
    clear_key = stream_key
    async with ctx.db.system_tx() as session:
        if stream_key:
            parsed = ingest_service.parse_obs_key(stream_key)
            if parsed is None:
                raise PermissionDeniedError("Clé d'ingestion invalide.", code="invalid_stream_key")
            public_id, secret = parsed
            key = await ingest_service.authenticate_publisher(
                session, public_id=public_id, secret=secret
            )
            org_id = key.organization_id
        elif organization_id is not None:
            active = await ingest_service.get_active_key(session, organization_id)
            if active is None:
                raise NotFoundError("Aucune clé d'ingestion active.", code="stream_key_not_found")
            org_id = organization_id
        else:
            raise AuthenticationError(
                "Fournissez la clé (?key=) ou connectez-vous.",
                code="unauthenticated",
            )
        result = await ingest_nodes.resolve_for_organization(
            session, ctx.settings, organization_id=org_id, new_server=new_server
        )

    payload = IngestResolveOut(
        status=result.status,
        ingest_api_url=result.ingest_api_url,
        rtmp_url=result.rtmp_url,
        analysis_url=result.analysis_url,
        public_hostname=result.public_hostname,
        message=result.message,
    )
    resolve_link = result.ingest_api_url
    if clear_key:
        from urllib.parse import quote

        resolve_link = f"{result.ingest_api_url}?key={quote(clear_key, safe='')}"

    if redirect and result.status == "ready" and result.rtmp_url:
        return RedirectResponse(url=result.rtmp_url, status_code=status.HTTP_302_FOUND)
    if html:
        page = render_resolve_page(
            status=result.status,
            message=result.message,
            rtmp_url=result.rtmp_url if result.status == "ready" else None,
            stream_key=clear_key,
            resolve_url=resolve_link,
            edge_rtmp_url=ctx.settings.edge_rtmp_url,
        )
        code = status.HTTP_202_ACCEPTED if result.status == "starting" else status.HTTP_200_OK
        if result.status == "unavailable":
            code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HTMLResponse(status_code=code, content=page)
    code = status.HTTP_202_ACCEPTED if result.status == "starting" else status.HTTP_200_OK
    if result.status == "unavailable":
        code = status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=code, content=payload.model_dump(mode="json"))


@router.post(
    "/ingest/key/rotate",
    response_model=StreamKeyOut,
    status_code=status.HTTP_201_CREATED,
)
async def rotate_ingest_key(
    body: StreamKeyIssueRequest,
    principal: CurrentPrincipal,
    ctx: Ctx,
    meta: Meta,
) -> StreamKeyOut:
    return await issue_ingest_key(body, principal, ctx, meta)


@router.delete("/ingest/key", response_model=Message)
async def revoke_ingest_key(principal: CurrentPrincipal, ctx: Ctx, meta: Meta) -> Message:
    _require_ingest_keys()
    if not principal.can_manage_organization:
        raise PermissionDeniedError(
            "Seul un administrateur de l'espace peut révoquer la clé d'ingestion.",
            code="insufficient_role",
        )
    async with ctx.db.system_tx() as session:
        revoked = await ingest_service.revoke_active_key(
            session,
            organization_id=principal.organization_id,
            user_id=principal.user_id,
            meta=meta,
        )
    if not revoked:
        raise NotFoundError("Aucune clé d'ingestion active.", code="stream_key_not_found")
    return Message(message="Clé d'ingestion révoquée.")


@router.get("/ingest/sessions", response_model=StreamSessionList)
async def list_ingest_sessions(principal: CurrentPrincipal, ctx: Ctx) -> StreamSessionList:
    _require_ingest_keys()
    # system_tx: closing sessions writes status (tenant app role is read-only).
    kicks: list[ingest_nodes.PublisherKick] = []
    async with ctx.db.system_tx() as session:
        stale = await ingest_service.close_stale_sessions(
            session, organization_id=principal.organization_id
        )
        if stale:
            kicks = await ingest_nodes.schedule_idle_termination(
                session, organization_id=principal.organization_id
            )
        items = await ingest_service.list_recent_sessions(session, principal.organization_id)
    ingest_nodes.kick_publishers(ctx.settings, kicks)
    return StreamSessionList(items=[_session_out(item) for item in items])


@router.get("/ingest/sessions/{session_id}", response_model=StreamSessionOut)
async def get_ingest_session(
    session_id: uuid.UUID, principal: CurrentPrincipal, ctx: Ctx
) -> StreamSessionOut:
    _require_ingest_keys()
    async with ctx.db.system_tx() as session:
        stream = await ingest_service.get_session_for_org(
            session, principal.organization_id, session_id
        )
    return _session_out(stream)


@router.get("/ingest/playback", response_model=LivePlaybackOut)
async def get_live_playback(
    principal: CurrentPrincipal,
    ctx: Ctx,
    slot: int | None = None,
) -> LivePlaybackOut:
    """Live preview metadata — session auth only, no OBS stream secret."""
    _require_ingest_keys()
    info = await playback_service.playback_for_principal(ctx, principal, slot=slot)
    return LivePlaybackOut(**playback_service.info_to_dict(info, ctx.settings))


@router.get("/ingest/playback/hls/{file_path:path}")
async def proxy_live_hls(
    file_path: str,
    principal: CurrentPrincipal,
    ctx: Ctx,
    slot: int | None = None,
) -> Response:
    """Authenticated HLS proxy for the org's live (session → dedicated agent)."""
    _require_ingest_keys()
    if not file_path or ".." in file_path:
        raise NotFoundError("Segment introuvable.", code="preview_not_found")
    info = await playback_service.playback_for_principal(ctx, principal, slot=slot)
    body, content_type = await playback_service.proxy_hls(ctx, info, file_path=file_path)
    return Response(
        content=body,
        media_type=content_type,
        headers={"Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"},
    )


def _is_loopback(ip: str | None) -> bool:
    if not ip:
        return False
    return ip in ("127.0.0.1", "::1", "localhost") or ip.startswith("127.")


def _caller_ip(request: Request) -> str | None:
    state_ip = getattr(request.state, "client_ip", None)
    if isinstance(state_ip, str) and state_ip:
        return state_ip
    return request.client.host if request.client else None


@router.post("/ingest/hooks/auth")
async def mediamtx_auth(body: IngestAuthHookRequest, request: Request, ctx: Ctx) -> Response:
    """MediaMTX auth for a publish.

    OBS connects to the shared edge. That edge is not a dedicated spot, so a
    missing node is allowed. A node is required to belong to this account when
    the publisher is the spot itself. The edge only relays after EC2 confirms
    that spot is running.
    """
    _require_hook_secret(request, ctx)
    if body.action not in ("publish", "publishs"):
        # Readers never need the user's OBS secret:
        # - loopback: local ffmpeg / agent HLS
        # - preview token: short-lived HMAC from the API (dashboard/admin)
        # - legacy allow when IP omitted (on-box relay)
        if _is_loopback(body.ip):
            return Response(status_code=200)
        public_id = _public_id_from_hook(body)
        token = None
        if body.query:
            values = parse_qs(body.query.lstrip("?"))
            token = (values.get("token") or [None])[0]
        if (
            public_id
            and token
            and playback_service.verify_preview_token(ctx.settings, token, public_id=public_id)
        ):
            return Response(status_code=200)
        return Response(status_code=200)
    public_id = _public_id_from_hook(body)
    secret = _secret_from_hook(body)
    if public_id is None:
        raise PermissionDeniedError("Clé d'ingestion invalide.", code="invalid_stream_key")
    # On-box Streamlink republishes to loopback MediaMTX without the OBS secret.
    if secret is None and not _is_loopback(body.ip):
        raise PermissionDeniedError("Clé d'ingestion invalide.", code="invalid_stream_key")
    protocol = _PROTOCOL_MAP.get(body.protocol.lower(), IngestProtocol.RTMP)
    async with ctx.db.system_tx() as session:
        if secret is None:
            key = await ingest_service.find_key_by_public_id(session, public_id)
            if key is None:
                raise PermissionDeniedError(
                    "Clé d'ingestion invalide.", code="invalid_stream_key"
                )
        else:
            key = await ingest_service.authenticate_publisher(
                session, public_id=public_id, secret=secret
            )
        await ingest_nodes.assert_can_go_live(session, key.organization_id)
        caller = _caller_ip(request)
        node = await ingest_nodes.find_node_by_hostname(session, caller)
        if node is None and ctx.settings.environment in ("test", "local"):
            node = await ingest_nodes.get_dedicated_node(session, key.organization_id)
        if node is not None:
            prefix = f"dedicated-{key.organization_id}"
            if node.name != prefix and not node.name.startswith(f"{prefix}-"):
                raise PermissionDeniedError(
                    "Cette instance n'appartient pas à ce compte.",
                    code="direct_ingest_required",
                )
        if node is not None:
            # Only this publisher's spot. node_id=None cancels every live.
            await ingest_nodes.cancel_idle_termination(
                session,
                organization_id=key.organization_id,
                node_id=node.id,
            )
        await ingest_nodes.touch_heartbeat(session, node)
        from app.services.ingest_slots import slot_from_path

        live_slot = slot_from_path(body.path)
        stream = await ingest_service.open_session_for_publish(
            session,
            key=key,
            protocol=protocol,
            remote_ip=body.ip,
            ingest_node_id=node.id if node is not None else None,
            slot=live_slot,
        )
        if node is not None and stream.ingest_node_id is None:
            stream.ingest_node_id = node.id
            await session.flush()
        from app.tasks.queue import enqueue

        # Per-live idempotency: every new session can (re)launch a spot after
        # idle terminate. Forever-org keys blocked relaunch on the next live.
        await enqueue(
            session,
            "ingest.ensure_node",
            {
                "organization_id": str(key.organization_id),
                "stream_session_id": str(stream.id),
            },
            queue="ingest",
            organization_id=key.organization_id,
            idempotency_key=f"ensure-node:{key.organization_id}:{stream.id}",
        )
        _pipeline_audit(
            session,
            "ingest.publish_auth",
            organization_id=key.organization_id,
            stream_id=stream.id,
            request=request,
            details={
                "path": body.path,
                "protocol": body.protocol,
                "ip": body.ip,
                "node_id": str(node.id) if node else None,
                "node_host": node.public_hostname if node else None,
            },
        )
    # Return immediately — MediaMTX auth must stay fast or OBS flaps / times out.
    # Spot boot: ingest.ensure_node (drain cron) + edge relay-target sync launch.
    return Response(status_code=200)


@router.get("/ingest/hooks/relay-target", response_model=IngestRelayTargetOut)
async def relay_target(
    request: Request,
    ctx: Ctx,
    path: Annotated[str, Query(min_length=1, max_length=255)],
) -> IngestRelayTargetOut:
    """Edge polls this while OBS is publishing, to learn where to ffmpeg-push.

    ``ready`` means the dedicated instance is up and the edge may push.
    ``disconnect`` means OBS must be kicked: quota, reconnect budget, or a
    spot that is not ready. Leaving the publisher up in those states shows a
    false "connected" in OBS while the dashboard is not receiving the live.
    """
    _require_hook_secret(request, ctx)

    def _disconnect(message: str) -> IngestRelayTargetOut:
        return IngestRelayTargetOut(status="disconnect", rtmp_push_url=None, message=message)

    kicks: list[ingest_nodes.PublisherKick] = []

    def _finish(message: str) -> IngestRelayTargetOut:
        ingest_nodes.kick_publishers(ctx.settings, kicks)
        return _disconnect(message)

    public_id = _public_id_from_path(path)
    if public_id is None:
        return _disconnect("Chemin RTMP invalide.")
    async with ctx.db.system_tx() as session:
        key = await ingest_service.find_key_by_public_id(session, public_id)
        if key is None:
            return _disconnect("Clé inconnue.")
        from app.services.ingest_slots import slot_from_path

        live_slot = slot_from_path(path)
        try:
            await ingest_nodes.assert_can_go_live(session, key.organization_id)
            cap = await ingest_nodes.plan_live_cap(session, key.organization_id)
            if live_slot >= cap:
                await ingest_service.close_open_sessions(
                    session,
                    organization_id=key.organization_id,
                    stream_key_id=key.id,
                    reason=StreamEndReason.ERROR,
                    slot=live_slot,
                )
                return _finish("Votre offre n'autorise pas un live de plus.")
            result = await ingest_nodes.resolve_for_organization(
                session,
                ctx.settings,
                organization_id=key.organization_id,
                slot=live_slot,
            )
        except PermissionDeniedError as exc:
            code = getattr(exc, "code", "") or ""
            reason = {
                "quota_exhausted": StreamEndReason.QUOTA_EXHAUSTED,
                "subscription_inactive": StreamEndReason.ACCOUNT_SUSPENDED,
                "subscription_required": StreamEndReason.ACCOUNT_SUSPENDED,
            }.get(code, StreamEndReason.ERROR)
            await ingest_service.close_open_sessions(
                session,
                organization_id=key.organization_id,
                stream_key_id=key.id,
                reason=reason,
                slot=None if code == "quota_exhausted" else live_slot,
            )
            if code == "quota_exhausted":
                kicks.extend(
                    await ingest_nodes.schedule_idle_termination(
                        session, organization_id=key.organization_id
                    )
                )
            _pipeline_audit(
                session,
                "ingest.relay_target",
                organization_id=key.organization_id,
                stream_id=None,
                request=request,
                outcome=AuditOutcome.FAILURE,
                details={"path": path, "error": code or "forbidden", "disconnect": True},
            )
            return _finish(getattr(exc, "message", None) or "Accès refusé.")
        if result.status != "ready" or not result.rtmp_url:
            # Spot still booting, lost, or unreachable. Do not keep a live row:
            # the edge kicks OBS instead of polling with a green "connected".
            await ingest_service.close_open_sessions(
                session,
                organization_id=key.organization_id,
                stream_key_id=key.id,
                reason=StreamEndReason.SIGNAL_LOST,
                slot=live_slot,
            )
            _pipeline_audit(
                session,
                "ingest.relay_target",
                organization_id=key.organization_id,
                stream_id=None,
                request=request,
                outcome=AuditOutcome.FAILURE,
                details={
                    "path": path,
                    "status": result.status,
                    "disconnect": True,
                    "message": result.message,
                },
            )
            return _finish(result.message or "Instance pas prête.")
        try:
            # Edge only polls this while the MediaMTX path is still ready —
            # proof OBS is publishing. Resume flaps and refresh liveness.
            stream, opened = await ingest_service.ensure_session_for_publisher(
                session,
                key=key,
                protocol=IngestProtocol.RTMP,
                remote_ip=None,
                ingest_node_id=result.node_id,
                slot=live_slot,
                publisher_connected=True,
            )
        except PermissionDeniedError as exc:
            # Reconnect budget spent, or an admin stop. The session stays
            # closed; the edge must drop OBS so it does not look live.
            kicks.extend(
                await ingest_nodes.schedule_idle_termination(
                    session, organization_id=key.organization_id
                )
            )
            return _finish(getattr(exc, "message", None) or "Live arrêté.")
        if opened:
            from app.tasks.queue import enqueue

            await enqueue(
                session,
                "ingest.ensure_node",
                {
                    "organization_id": str(key.organization_id),
                    "stream_session_id": str(stream.id),
                },
                queue="ingest",
                organization_id=key.organization_id,
                idempotency_key=f"ensure-node:{key.organization_id}:{stream.id}",
            )
            _pipeline_audit(
                session,
                "ingest.publish_auth",
                organization_id=key.organization_id,
                stream_id=stream.id,
                request=request,
                details={
                    "path": path,
                    "protocol": "rtmp",
                    "via": "relay",
                    "node_id": str(result.node_id) if result.node_id else None,
                },
            )
        push_url: str | None = None
        if result.status == "ready" and result.rtmp_url:
            push = result.rtmp_url.rstrip("/")
            parts = [p for p in path.strip("/").split("/") if p]
            if len(parts) >= 2 and parts[0] == "live":
                suffix = "/".join(parts[1:])
                push_url = f"{push}/{suffix}"
            else:
                push_url = f"{push}/{path.strip('/')}"
        # The edge is opening the tunnel for /live. Start the speech spot now,
        # with the first 5-minute segment, instead of when that segment is analyzed.
        if push_url:
            await asr_spot.reconcile(session, ctx.settings)
        # Do not spam the pipeline journal while the spot/MediaMTX is still
        # warming (edge polls every ~3s). Audit only ready / terminal states.
        if result.status != "starting":
            _pipeline_audit(
                session,
                "ingest.relay_target",
                organization_id=key.organization_id,
                stream_id=stream.id if stream else None,
                request=request,
                outcome=(
                    AuditOutcome.SUCCESS
                    if result.status == "ready" and push_url
                    else AuditOutcome.FAILURE
                ),
                details={
                    "path": path,
                    "status": result.status,
                    "host": result.public_hostname,
                    "message": result.message,
                    "has_push_url": bool(push_url),
                    "speech": "start" if push_url else "skip",
                },
            )
        if push_url:
            return IngestRelayTargetOut(
                status="ready",
                rtmp_push_url=push_url,
                message="Relay prêt.",
            )
        await ingest_service.close_open_sessions(
            session,
            organization_id=key.organization_id,
            stream_key_id=key.id,
            reason=StreamEndReason.SIGNAL_LOST,
            slot=live_slot,
        )
        return _finish(result.message or "Instance pas prête.")


@router.post("/ingest/hooks/event", response_model=IngestEventHookOut)
async def mediamtx_event(
    body: IngestEventHookRequest, request: Request, ctx: Ctx
) -> IngestEventHookOut:
    """Publisher disconnect / segment upload ack / heartbeat from the EC2 agent.

    Segment analysis (frames / ASR / Luna) runs on the per-user spot (:8080).
    This hook only acks uploads and session state — it never runs FFmpeg/Luna.
    """
    _require_hook_secret(request, ctx)
    public_id = _public_id_from_path(body.path)
    if public_id is None:
        return IngestEventHookOut(message="ignored")
    stream_session_id = None
    hook_message = "ok"
    hook_stop = False
    kicks: list[ingest_nodes.PublisherKick] = []
    async with ctx.db.system_tx() as session:
        key = await ingest_service.find_key_by_public_id(session, public_id)
        if key is None:
            return IngestEventHookOut(message="ignored")
        caller = _caller_ip(request)
        node = await ingest_nodes.find_node_by_hostname(session, caller)
        await ingest_nodes.touch_heartbeat(session, node)
        stream_query = (
            select(StreamSession)
            .where(
                StreamSession.organization_id == key.organization_id,
                StreamSession.stream_key_id == key.id,
                StreamSession.status.in_(
                    (
                        StreamSessionStatus.PENDING,
                        StreamSessionStatus.LIVE,
                        StreamSessionStatus.INTERRUPTED,
                        StreamSessionStatus.FINALIZING,
                    )
                ),
            )
            .order_by(StreamSession.created_at.desc())
            .limit(1)
        )
        if node is not None:
            bound = (
                await session.execute(stream_query.where(StreamSession.ingest_node_id == node.id))
            ).scalar_one_or_none()
            stream = bound
        else:
            stream = None
        if stream is None:
            stream = (await session.execute(stream_query)).scalar_one_or_none()
        event = body.event.lower()
        if stream is None and event in ("publisher_ready", "start", "segment"):
            # OBS can stay connected after the previous session was closed.
            # Stall ticks must not open a new live — they fire when the recorder
            # has no publisher.
            try:
                from app.services.ingest_slots import slot_from_path

                stream, opened = await ingest_service.ensure_session_for_publisher(
                    session,
                    key=key,
                    protocol=_PROTOCOL_MAP.get(body.protocol.lower(), IngestProtocol.RTMP),
                    remote_ip=body.ip,
                    ingest_node_id=node.id if node is not None else None,
                    slot=slot_from_path(body.path),
                    publisher_connected=event in ("publisher_ready", "start", "segment"),
                )
            except PermissionDeniedError as exc:
                if getattr(exc, "code", None) == "admin_stopped":
                    return IngestEventHookOut(message="admin_stopped", stop=True)
                return IngestEventHookOut(message="no_open_session")
            if opened:
                from app.tasks.queue import enqueue

                await enqueue(
                    session,
                    "ingest.ensure_node",
                    {
                        "organization_id": str(key.organization_id),
                        "stream_session_id": str(stream.id),
                    },
                    queue="ingest",
                    organization_id=key.organization_id,
                    idempotency_key=f"ensure-node:{key.organization_id}:{stream.id}",
                )
        if stream is None:
            return IngestEventHookOut(message="no_open_session")
        stream_session_id = stream.id
        if event in ("publisher_disconnect", "end", "stop"):
            # Soft interrupt: MediaMTX flaps / encoder stalls must not end an
            # otherwise healthy live. Finalize only after a grace window.
            from app.tasks.queue import enqueue

            await ingest_service.interrupt_session(
                session, stream, reason=StreamEndReason.PUBLISHER_ENDED
            )
            if stream.status not in ingest_service.OPEN_SESSION_STATUSES:
                from app.services.ingest_slots import slot_from_path

                kicks.extend(
                    await ingest_nodes.schedule_idle_termination(
                        session,
                        organization_id=key.organization_id,
                        slot=slot_from_path(body.path),
                    )
                )
            await enqueue(
                session,
                "ingest.finalize_interrupted",
                {"stream_session_id": str(stream.id)},
                queue="ingest",
                organization_id=key.organization_id,
                run_at=datetime.now(UTC) + timedelta(minutes=3),
                max_attempts=3,
            )
            # Keep the spot warm during the grace window (finalize / stale
            # closer schedules termination if the publisher never returns).
        elif event == "segment" and body.storage_key and body.sequence is not None:
            # Buffer reached the spot. Do not bill here — usage must match the
            # analyzed duration from segment-analysis. Still gate on quota so
            # the recorder stops cutting once nothing remains.
            from app.services import entitlements

            ent = await entitlements.get_entitlement(session, key.organization_id)
            if ent.quota.exhausted or ent.quota.remaining_ms <= 0:
                hook_message = "quota_exhausted"
                hook_stop = True
                if stream.status in (
                    StreamSessionStatus.PENDING,
                    StreamSessionStatus.LIVE,
                    StreamSessionStatus.INTERRUPTED,
                    StreamSessionStatus.FINALIZING,
                ):
                    await ingest_service.close_session(
                        session, stream, reason=StreamEndReason.QUOTA_EXHAUSTED
                    )
                    kicks.extend(
                        await ingest_nodes.schedule_idle_termination(
                            session, organization_id=key.organization_id
                        )
                    )
            else:
                # A finished buffer is media only while the publisher is still
                # up. Resuming an interrupted live here marked the dashboard
                # "en direct" after OBS had already quit.
                if stream.status in (
                    StreamSessionStatus.PENDING,
                    StreamSessionStatus.LIVE,
                ):
                    ingest_service.clear_reconnect_attempts(stream)
                    stream.last_media_at = datetime.now(UTC)
                    await session.flush()
                    keep_id = node.id if node is not None else stream.ingest_node_id
                    if keep_id is not None:
                        await ingest_nodes.cancel_idle_termination(
                            session,
                            organization_id=key.organization_id,
                            node_id=keep_id,
                        )
        elif event in ("processed", "tick"):
            # The segment loop emits this when ffmpeg stalls — including after
            # OBS has gone. It is not proof of a publisher, so it must not
            # resume an interrupted live or refresh last_media_at (that kept
            # "En direct" up forever and blocked the stale closer).
            pass
        elif event in ("lost", "signal_lost"):
            from app.services.ingest_slots import slot_from_path

            await ingest_service.close_session(session, stream, reason=StreamEndReason.SIGNAL_LOST)
            kicks.extend(
                await ingest_nodes.schedule_idle_termination(
                    session,
                    organization_id=key.organization_id,
                    slot=slot_from_path(body.path),
                )
            )
        elif event in ("publisher_ready", "start"):
            await ingest_service.resume_session(session, stream)
            stream.last_media_at = datetime.now(UTC)
            await session.flush()
            keep_id = node.id if node is not None else stream.ingest_node_id
            if keep_id is not None:
                await ingest_nodes.cancel_idle_termination(
                    session,
                    organization_id=key.organization_id,
                    node_id=keep_id,
                )
        _pipeline_audit(
            session,
            f"ingest.event.{event}",
            organization_id=key.organization_id,
            stream_id=stream.id,
            request=request,
            details={
                "path": body.path,
                "sequence": body.sequence,
                "storage_key": body.storage_key,
                "size_bytes": body.size_bytes,
                "processed_ms": body.processed_ms,
            },
        )
        _terminated, due = await ingest_nodes.terminate_due_nodes(session, ctx.settings)
        kicks.extend(due)
        # Stall ticks are not a live. Every real publisher event starts Whisper
        # with the first live and refreshes the idle clock when the last one ends.
        if event not in ("processed", "tick"):
            await asr_spot.reconcile(session, ctx.settings)
    ingest_nodes.kick_publishers(ctx.settings, kicks)
    return IngestEventHookOut(
        message=hook_message, stop=hook_stop, stream_session_id=stream_session_id
    )


@router.get("/ingest/hooks/boot-code")
def ingest_boot_code(request: Request, ctx: Ctx, compact: int = 0) -> Response:
    """Agent sources for a spot boot. Kept off EC2 user-data (16 KiB gzip cap)."""
    _require_hook_secret(request, ctx)
    from app.services.ingest_launcher import AwsSpotLauncher

    blob = AwsSpotLauncher(ctx.settings).boot_bundle_gzip(compact=bool(compact))
    return Response(
        content=blob,
        media_type="application/gzip",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/ingest/hooks/asr", response_model=AsrSpotOut)
async def asr_spot_hook(request: Request, ctx: Ctx) -> AsrSpotOut:
    """Start the shared Whisper spot if a live needs it, then return its URL.

    Empty while the instance is still booting. The ingest box retries this.
    """
    _require_hook_secret(request, ctx)
    async with ctx.db.system_tx() as session:
        await asr_spot.reconcile(session, ctx.settings)
        url = await asr_spot.current_url(session)
        return AsrSpotOut(url=url, error="" if url else await asr_spot.current_error(session))


@router.post("/ingest/hooks/asr-status", status_code=status.HTTP_204_NO_CONTENT)
async def asr_status_hook(body: AsrStatusIn, request: Request, ctx: Ctx) -> Response:
    """Speech box log: boot, weight download, CUDA load, or the error that stopped it."""
    _require_hook_secret(request, ctx)
    async with ctx.db.system_tx() as session:
        node = await asr_spot._node(session)
        if node is not None:
            asr_spot.apply_report(node, body.model_dump())
            await session.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/ingest/hooks/segment-gate", response_model=SegmentGateOut)
async def segment_gate(
    request: Request,
    ctx: Ctx,
    path: Annotated[str, Query(min_length=1, max_length=255)],
) -> SegmentGateOut:
    """Spot asks this before every ffmpeg window. Past the plan, it must not cut.

    The poll itself is not a publisher heartbeat. Refreshing the live here kept
    "En direct" on the dashboard after OBS was gone, because the recorder keeps
    asking even when ffmpeg has nothing to read.
    """
    _require_hook_secret(request, ctx)
    public_id = _public_id_from_path(path)
    if public_id is None:
        return SegmentGateOut(stop=True, record_seconds=0)
    kicks: list[ingest_nodes.PublisherKick] = []
    async with ctx.db.system_tx() as session:
        key = await ingest_service.find_key_by_public_id(session, public_id)
        if key is None:
            result = SegmentGateOut(stop=True, record_seconds=0)
        else:
            from app.services import entitlements
            from app.services.ingest_slots import slot_from_path

            # Segment loop polls prove the current spot is alive (match by IP so
            # leaked predecessor boxes cannot keep a new row forever healthy).
            caller = _caller_ip(request)
            node = await ingest_nodes.find_node_by_hostname(session, caller)
            await ingest_nodes.touch_heartbeat(session, node)
            ent = await entitlements.get_entitlement(session, key.organization_id)
            remaining = ent.quota.remaining_ms
            if ent.quota.exhausted or remaining <= 0:
                await ingest_service.close_open_sessions(
                    session,
                    organization_id=key.organization_id,
                    stream_key_id=key.id,
                    reason=StreamEndReason.QUOTA_EXHAUSTED,
                )
                kicks.extend(
                    await ingest_nodes.schedule_idle_termination(
                        session, organization_id=key.organization_id
                    )
                )
                result = SegmentGateOut(stop=True, record_seconds=0)
            elif await ingest_service.admin_stop_hold(
                session,
                organization_id=key.organization_id,
                stream_key_id=key.id,
            ):
                result = SegmentGateOut(stop=True, record_seconds=0)
            else:
                stream = await ingest_service.recording_session_for_gate(
                    session, key=key, slot=slot_from_path(path)
                )
                if stream is None:
                    result = SegmentGateOut(stop=True, record_seconds=0)
                else:
                    keep = node.id if node is not None else stream.ingest_node_id
                    if keep is not None:
                        await ingest_nodes.cancel_idle_termination(
                            session,
                            organization_id=key.organization_id,
                            node_id=keep,
                        )
                    # Watch/VOD can buffer several minutes before the first
                    # 5‑min cut. Without a liveness touch here, close_stale_sessions
                    # (12 min) ends the live while the recorder is still waiting,
                    # after which every gate poll returns stop and no highlight
                    # can ever land. Only extend before any media is billed —
                    # once segments flow, their events own last_media_at.
                    if (
                        node is not None
                        and (stream.media_duration_ms or 0) <= 0
                        and (stream.processed_ms or 0) <= 0
                    ):
                        stream.last_media_at = datetime.now(UTC)
                    await asr_spot.reconcile(session, ctx.settings)
                    from sqlalchemy import func

                    from app.models.media import MediaSegment

                    max_seq = (
                        await session.execute(
                            select(func.max(MediaSegment.sequence)).where(
                                MediaSegment.stream_session_id == stream.id
                            )
                        )
                    ).scalar_one_or_none()
                    result = SegmentGateOut(
                        stop=False,
                        record_seconds=min(300, remaining // 1000),
                        next_sequence=(int(max_seq) + 1) if max_seq is not None else 0,
                    )
    ingest_nodes.kick_publishers(ctx.settings, kicks)
    return result


@router.post("/ingest/hooks/segment-analysis", response_model=SegmentAnalysisHookOut)
async def segment_analysis_persist(
    body: SegmentAnalysisHookRequest, request: Request, ctx: Ctx
) -> SegmentAnalysisHookOut:
    """Thin DB write for highlights already extracted on the per-user EC2 :8080 agent.

    Never downloads video, never runs FFmpeg/ASR/Bedrock — that work stays on the spot.
    """
    _require_hook_secret(request, ctx)
    from app.services.bedrock_luna import (
        CameraBox,
        ViralMoment,
        place_payoff_window,
        restrain_score,
    )
    from app.services.segment_pipeline import WINDOW_MS, persist_segment_analysis
    from app.services.spike_signals import (
        enrich_moments,
        fit_moments_to_media,
        fuse_moments,
        keep_visible_video,
    )

    diagnostics = body.diagnostics or {}
    spikes = list(diagnostics.get("spikes") or [])
    words = list(body.transcript_words or [])
    raw_duration = diagnostics.get("duration_ms")
    try:
        reported_ms = int(raw_duration) if raw_duration is not None else 0
    except (TypeError, ValueError):
        reported_ms = 0
    # Billing may inflate a short probe; moment windows must track playable media
    # or Remotion freezes the last frame past EOF with no audio.
    media_ms = (
        ingest_service.analysis_media_ms(
            reported_ms=reported_ms,
            size_bytes=body.size_bytes,
            frames=body.frames,
            window_ms=WINDOW_MS,
        )
        or WINDOW_MS
    )
    segment_camera = (
        diagnostics.get("camera") if isinstance(diagnostics.get("camera"), dict) else None
    )
    incoming = []
    for item in body.moments:
        data = item.model_dump()
        start, end = place_payoff_window(
            data["start_ms"], data["end_ms"], data.get("peak_ms"), segment_ms=media_ms
        )
        data["start_ms"] = start
        data["end_ms"] = end
        incoming.append(data)
    fused = fit_moments_to_media(
        enrich_moments(
            keep_visible_video(
                fuse_moments(
                    incoming,
                    spikes,
                    words,
                    media_ms,
                ),
                frames=body.frames,
                words=words,
                spikes=spikes,
                duration_ms=media_ms,
            ),
            words,
            camera=segment_camera,
        ),
        media_ms,
    )
    from app.services.spike_signals import _parse_camera

    moments: list[ViralMoment] = []
    for raw in fused:
        cam = _parse_camera(raw.get("camera") if isinstance(raw.get("camera"), dict) else {})
        triggers = [
            item for item in (raw.get("triggers") or []) if item in ("chat", "audio", "video")
        ]
        score = restrain_score(
            float(raw.get("score") or 0), raw.get("payoff"), raw.get("presence")
        )
        if score is None:
            continue
        moments.append(
            ViralMoment(
                start_ms=int(raw["start_ms"]),
                end_ms=int(raw["end_ms"]),
                score=score,
                title=str(raw.get("title") or "Moment fort")[:200],
                description=str(raw.get("description") or "")[:2000],
                hashtags=[str(tag) for tag in (raw.get("hashtags") or [])][:12],
                words=list(raw.get("words") or []),
                camera=CameraBox(
                    detected=bool(cam["detected"]),
                    x=int(cam["x"]),
                    y=int(cam["y"]),
                ),
                category=str(raw.get("category") or "punchline")[:32],
                triggers=tuple(triggers)[:4],
            )
        )

    async with ctx.db.system_tx() as session:
        stream = await session.get(StreamSession, body.stream_session_id)
        if stream is None:
            raise NotFoundError("Session introuvable.", code="stream_not_found")
        from sqlalchemy import func, select as sa_select

        from app.models.billing import UsageRecord
        from app.models.media import MediaSegment
        from app.services import entitlements

        # One charge per file. A reused sequence number used to skip the meter
        # and still insert a fresh batch of highlights.
        storage_key = body.storage_key
        sequence = int(body.sequence)
        charge_key = ingest_service.usage_charge_key(stream.id, storage_key)
        prior = (
            await session.execute(
                sa_select(UsageRecord.id, UsageRecord.created_at).where(
                    UsageRecord.idempotency_key == charge_key
                )
            )
        ).one_or_none()
        if prior is not None:
            billed_at = prior.created_at
            if billed_at is not None and billed_at.tzinfo is None:
                billed_at = billed_at.replace(tzinfo=UTC)
            # True on-box retries land within seconds. Mid-session spot relaunch
            # resets local seq to 0 and re-uploads under the same S3 key minutes
            # later — remap so the new cut is still billed and stored.
            fresh_replay = billed_at is not None and datetime.now(UTC) - billed_at < timedelta(
                minutes=3
            )
            if fresh_replay:
                return SegmentAnalysisHookOut(
                    message="ok",
                    moments=0,
                    stream_session_id=stream.id,
                )
            max_seq = (
                await session.execute(
                    sa_select(func.max(MediaSegment.sequence)).where(
                        MediaSegment.stream_session_id == stream.id
                    )
                )
            ).scalar_one_or_none()
            sequence = (int(max_seq) + 1) if max_seq is not None else sequence + 1
            base, _, ext = storage_key.rpartition(".")
            suffix = ext or "mp4"
            stem = base or storage_key
            storage_key = f"{stem}_r{sequence}.{suffix}"
            charge_key = ingest_service.usage_charge_key(stream.id, storage_key)
            log.info(
                "ingest.segment_key_remapped",
                stream_id=str(stream.id),
                from_key=body.storage_key,
                to_key=storage_key,
                sequence=sequence,
            )
        ent = await entitlements.get_entitlement(session, stream.organization_id)
        # Analysis finishing is not the publisher coming back. Reopening the
        # session here kept a dead live on "En direct" for every new highlight.
        if ent.quota.exhausted or ent.quota.remaining_ms <= 0:
            if stream.status in ingest_service.OPEN_SESSION_STATUSES:
                await ingest_service.close_session(
                    session, stream, reason=StreamEndReason.QUOTA_EXHAUSTED
                )
            return SegmentAnalysisHookOut(
                message="quota_exhausted",
                moments=0,
                stream_session_id=stream.id,
            )
        bill = ingest_service.analysis_bill_ms(
            reported_ms=reported_ms,
            size_bytes=body.size_bytes,
            frames=body.frames,
            remaining_ms=ent.quota.remaining_ms,
            window_ms=WINDOW_MS,
        )
        if bill <= 0:
            return SegmentAnalysisHookOut(
                message="ok",
                moments=0,
                stream_session_id=stream.id,
            )
        from app.services.highlight_taste import apply_taste, load_taste_samples
        from app.services.onboarding import highlight_min_score_for

        taste_samples = await load_taste_samples(session, stream.organization_id)
        before_taste = len(moments)
        moments = apply_taste(moments, taste_samples)
        dropped_taste = before_taste - len(moments)
        min_score = await highlight_min_score_for(session, stream.organization_id)
        before = len(moments)
        moments = [item for item in moments if float(item.score) + 1e-6 >= min_score]
        dropped_score = before - len(moments)
        kept = [item for item in moments if item.start_ms < bill]
        dropped_quota = len(moments) - len(kept)
        moments = kept
        before_consumed = ent.quota.consumed_ms
        snapshot = await ingest_service.record_processed_tick(
            session,
            stream,
            processed_ms=bill,
            media_end_ms=(stream.processed_ms or 0) + bill,
            idempotency_key=charge_key,
            touch_liveness=False,
        )
        if snapshot.consumed_ms <= before_consumed:
            return SegmentAnalysisHookOut(
                message="quota_exhausted" if snapshot.exhausted else "ok",
                moments=0,
                stream_session_id=stream.id,
            )
        analysis_log = _segment_analysis_details(body, moments)
        analysis_log["sequence"] = sequence
        analysis_log["storage_key"] = storage_key
        if storage_key != body.storage_key:
            analysis_log["remapped_from"] = body.storage_key
        analysis_log["highlight_min_score"] = min_score
        analysis_log["taste_samples"] = len(taste_samples)
        if dropped_taste:
            analysis_log["dropped_by_taste"] = dropped_taste
        analysis_log["billed_ms"] = snapshot.consumed_ms - before_consumed
        analysis_log["media_duration_ms"] = media_ms
        if dropped_score:
            analysis_log["dropped_below_min_score"] = dropped_score
        if dropped_quota:
            analysis_log["dropped_past_quota"] = dropped_quota
        saved = await persist_segment_analysis(
            session,
            stream=stream,
            sequence=sequence,
            storage_key=storage_key,
            size_bytes=body.size_bytes,
            moments=moments,
            transcript_text=body.transcript_text,
            transcript_words=list(body.transcript_words or []),
            frames=body.frames,
            model=body.model,
            provider=body.provider or "onbox",
            diagnostics=analysis_log,
        )
        from app.services.clip_render import queue_auto_renders

        await queue_auto_renders(
            session,
            organization_id=stream.organization_id,
            highlight_ids=saved.highlight_ids,
        )
        if (
            stream.status in (StreamSessionStatus.LIVE, StreamSessionStatus.PENDING)
            and stream.ingest_node_id is not None
        ):
            await ingest_nodes.cancel_idle_termination(
                session,
                organization_id=stream.organization_id,
                node_id=stream.ingest_node_id,
            )
        _pipeline_audit(
            session,
            "ingest.segment_analysis",
            organization_id=stream.organization_id,
            stream_id=stream.id,
            request=request,
            details=analysis_log,
        )
        log.info("ingest.segment_analysis", stream_id=str(stream.id), **analysis_log)
        outcome = "quota_exhausted" if snapshot.exhausted else "ok"
    return SegmentAnalysisHookOut(
        message=outcome,
        moments=len(moments),
        stream_session_id=body.stream_session_id,
    )
