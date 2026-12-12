"""Ingest control plane: STREAMCLIP stream keys, live sessions, MediaMTX hooks.

Platform stream keys (Twitch, YouTube, Kick) are never requested or stored.
Only an HMAC of the STREAMCLIP secret is kept; the clear value is shown once.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.ids import uuid7
from app.models.enums import (
    ActorType,
    ConnectionStatus,
    IngestProtocol,
    StreamEndReason,
    StreamKeyStatus,
    StreamSessionStatus,
)
from app.models.media import StreamConnection, StreamKey, StreamSession
from app.services import entitlements
from app.services.audit import RequestMeta, audit

OPEN_SESSION_STATUSES = frozenset(
    {
        StreamSessionStatus.PENDING,
        StreamSessionStatus.LIVE,
        StreamSessionStatus.INTERRUPTED,
        StreamSessionStatus.FINALIZING,
    }
)

# Segments land about every 5 min. After ~2 missed segments with no real media
# (and no publisher_disconnect hook), treat the live as gone — covers abrupt
# OBS quits where MediaMTX never delivered runOnNotReady.
# Stall ticks, segment-gate polls, and finished analysis are not a publisher
# and must not extend this. Relay-target refreshes last_media_at only while
# the edge is actually pushing. Quota, reconnect exhaustion, and a spot that
# is not ready close the session and tell the edge to kick OBS.
STALE_MEDIA_AFTER = timedelta(minutes=12)
# ffprobe on a fragmented MP4 often reports a few milliseconds. That used to
# bill nothing visible while Luna still saved every highlight in the file.
_UNTRUSTED_DURATION_MS = 15_000
_SUBSTANTIAL_SEGMENT_BYTES = 1_000_000
# After an admin stop, ignore relay/agent republish long enough for the kick
# to land. A new OBS publish (edge auth, no dedicated node) is still accepted.
ADMIN_STOP_HOLD = timedelta(seconds=90)
# Soft-closed while OBS was still publishing (stale closer / flap finalize).
# Relay / segment-gate / publisher_ready may resume the same session id so the
# spot keeps writing into the same S3 prefix.
REOPEN_PUBLISHER_HELD_WITHIN = timedelta(minutes=45)
# Watch mode follows the platform, not a single RTMP socket. A false "offline"
# or a stalled Streamlink pull must rejoin the same live for the rest of the
# broadcast, including after the OBS reconnect budget is spent.
WATCH_REOPEN_WITHIN = timedelta(hours=18)
REOPENABLE_PUBLISHER_END_REASONS = frozenset(
    {
        StreamEndReason.SIGNAL_LOST,
        StreamEndReason.PUBLISHER_ENDED,
    }
)
# Soft reconnects (interrupt→resume or signal_lost reopen). Beyond this the
# live is marked disconnected and the dashboard returns to waiting.
MAX_RECONNECT_ATTEMPTS = 5
_RECONNECT_ERROR = "reconnect"
_RECONNECT_EXHAUSTED = "reconnect_exhausted"

_SECRET_PREFIX = "sc_live_"  # noqa: S105 - public prefix, not a credential
_PUBLIC_ID_BYTES = 9  # 12 char urlsafe


def hash_stream_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def generate_stream_secret() -> str:
    return _SECRET_PREFIX + secrets.token_urlsafe(32)


def generate_public_id() -> str:
    return secrets.token_urlsafe(_PUBLIC_ID_BYTES)[:16]


def session_slot(stream: StreamSession) -> int:
    """Tab index stored on ``title`` (``slot:N``). Untagged sessions are slot 0."""
    title = stream.title or ""
    if not title.startswith("slot:"):
        return 0
    try:
        return int(title.split(":", 1)[1])
    except ValueError:
        return 0


def parse_obs_key(raw: str) -> tuple[str, str] | None:
    """OBS stream key format: `{public_id}/{secret}`."""
    public_id, sep, secret = raw.strip().partition("/")
    if not sep or not public_id or not secret.startswith(_SECRET_PREFIX):
        return None
    return public_id, secret


@dataclass(frozen=True, slots=True)
class IngestEndpoints:
    ingest_api_url: str
    rtmps_url: str | None
    srt_url: str | None
    stream_key: str | None
    online: bool


def endpoints_for(
    settings: Settings,
    *,
    public_id: str,
    secret: str | None,
    instance_rtmp_url: str | None = None,
) -> IngestEndpoints:
    """Values shown in the product UI / OBS.

    RTMP URL   = one stable edge URL for every org (OBS Server field).
    Stream Key = {public_id}/{secret}  (shown once). Connecting starts the
    org's instance; the edge relays there. The dedicated IP stays internal.
    """
    from app.services.ingest_nodes import ingest_api_url

    _ = instance_rtmp_url
    stream_key = f"{public_id}/{secret}" if secret else None
    srt: str | None = None
    host = (settings.ingest_public_host or "").strip() or None
    if secret and host:
        srt = settings.ingest_srt_url or (
            f"srt://{host}:8890?streamid=publish:live/{public_id}:{secret}"
        )
        if "{public_id}" in srt:
            srt = srt.format(public_id=public_id, secret=secret)
    return IngestEndpoints(
        ingest_api_url=ingest_api_url(settings),
        rtmps_url=settings.edge_rtmp_url,
        srt_url=srt,
        stream_key=stream_key,
        online=settings.ingest_online,
    )


async def get_active_key(session: AsyncSession, organization_id: uuid.UUID) -> StreamKey | None:
    return (
        await session.execute(
            select(StreamKey).where(
                StreamKey.organization_id == organization_id,
                StreamKey.status == StreamKeyStatus.ACTIVE,
            )
        )
    ).scalar_one_or_none()


async def create_or_rotate_key(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    label: str = "",
    meta: RequestMeta | None = None,
) -> tuple[StreamKey, str]:
    """Revoke any active key and issue a new one. Returns (row, clear_secret)."""
    now = datetime.now(UTC)
    existing = await get_active_key(session, organization_id)
    if existing is not None:
        existing.status = StreamKeyStatus.REVOKED
        existing.revoked_at = now
        await session.flush()

    clear = generate_stream_secret()
    key = StreamKey(
        id=uuid7(),
        organization_id=organization_id,
        public_id=generate_public_id(),
        key_hash=hash_stream_secret(clear),
        key_hint=clear[-4:],
        label=(label or "").strip()[:80],
        status=StreamKeyStatus.ACTIVE,
        created_by_user_id=user_id,
    )
    session.add(key)
    await session.flush()
    if meta is not None:
        audit(
            session,
            "ingest.key_issued",
            meta=meta,
            actor_user_id=user_id,
            organization_id=organization_id,
            details={"public_id": key.public_id, "rotated": existing is not None},
        )
    return key, clear


async def revoke_active_key(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    meta: RequestMeta | None = None,
) -> bool:
    key = await get_active_key(session, organization_id)
    if key is None:
        return False
    key.status = StreamKeyStatus.REVOKED
    key.revoked_at = datetime.now(UTC)
    await session.flush()
    if meta is not None:
        audit(
            session,
            "ingest.key_revoked",
            meta=meta,
            actor_user_id=user_id,
            organization_id=organization_id,
            details={"public_id": key.public_id},
        )
    return True


async def find_key_by_public_id(session: AsyncSession, public_id: str) -> StreamKey | None:
    return (
        await session.execute(
            select(StreamKey).where(
                StreamKey.public_id == public_id, StreamKey.status == StreamKeyStatus.ACTIVE
            )
        )
    ).scalar_one_or_none()


async def authenticate_publisher(
    session: AsyncSession, *, public_id: str, secret: str
) -> StreamKey:
    key = await find_key_by_public_id(session, public_id)
    if key is None or not hmac.compare_digest(key.key_hash, hash_stream_secret(secret)):
        raise PermissionDeniedError("Clé d'ingestion invalide.", code="invalid_stream_key")
    return key


async def count_open_sessions(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    slot: int | None = None,
) -> int:
    rows = (
        await session.execute(
            select(StreamSession).where(
                StreamSession.organization_id == organization_id,
                StreamSession.status.in_(tuple(OPEN_SESSION_STATUSES)),
            )
        )
    ).scalars().all()
    if slot is None:
        return len(rows)
    count = 0
    for stream in rows:
        title = stream.title or ""
        marked = int(title.split(":", 1)[1]) if title.startswith("slot:") else 0
        if marked == slot:
            count += 1
    return count


async def open_session_for_publish(
    session: AsyncSession,
    *,
    key: StreamKey,
    protocol: IngestProtocol,
    remote_ip: str | None,
    ingest_node_id: uuid.UUID | None = None,
    slot: int = 0,
) -> StreamSession:
    """Start (or resume) a live session when MediaMTX accepts a publisher."""
    entitlement = await entitlements.get_entitlement(session, key.organization_id)
    if entitlement.quota.exhausted:
        raise PermissionDeniedError(
            "Quota mensuel épuisé : le traitement des lives est suspendu.",
            code="quota_exhausted",
        )

    now = datetime.now(UTC)
    key.last_used_at = now
    from app.models.media import IngestNode
    from app.services.ingest_nodes import plan_live_cap

    cap = await plan_live_cap(session, key.organization_id)
    if slot >= cap:
        raise ConflictError(
            "Votre offre n'autorise pas un live de plus.",
            code="concurrent_stream_limit",
        )
    open_rows = (
        await session.execute(
            select(StreamSession)
            .where(
                StreamSession.organization_id == key.organization_id,
                StreamSession.stream_key_id == key.id,
                StreamSession.status.in_(tuple(OPEN_SESSION_STATUSES)),
            )
            .order_by(StreamSession.created_at.desc())
        )
    ).scalars().all()

    def _marked_slot(stream: StreamSession) -> int | None:
        title = stream.title or ""
        if title.startswith("slot:"):
            try:
                return int(title.split(":", 1)[1])
            except ValueError:
                return None
        return None

    existing: StreamSession | None = None
    for candidate in open_rows:
        marked = _marked_slot(candidate)
        if marked is None and candidate.ingest_node_id is not None:
            bound = await session.get(IngestNode, candidate.ingest_node_id)
            if bound is not None:
                raw = (bound.details or {}).get("slot")
                marked = int(raw) if isinstance(raw, int) else 0
        if marked is None:
            marked = 0
        if marked == slot:
            existing = candidate
            break
    # A publish must not attach to a session another box is still recording.
    # A terminated spot does not own the session: reuse it so the same live
    # keeps its highlights instead of opening a second one that fills the cap.
    from app.services.ingest_nodes import node_occupies_live_slot

    if (
        existing is not None
        and ingest_node_id is not None
        and existing.ingest_node_id is not None
        and existing.ingest_node_id != ingest_node_id
    ):
        previous = await session.get(IngestNode, existing.ingest_node_id)
        if node_occupies_live_slot(previous.status if previous is not None else None):
            existing = None
        else:
            existing.ingest_node_id = ingest_node_id
    if (
        ingest_node_id is not None
        and await admin_stop_hold(
            session, organization_id=key.organization_id, stream_key_id=key.id
        )
    ):
        # The edge relay re-authenticates on the spot after a kick. Reject that
        # so OBS stays disconnected. A fresh OBS publish hits the edge (no node).
        raise PermissionDeniedError(
            "Ce live a été arrêté par un administrateur.",
            code="admin_stopped",
        )
    if existing is not None:
        existing.status = StreamSessionStatus.LIVE
        existing.protocol = protocol
        existing.last_media_at = now
        if existing.ingest_node_id is None and ingest_node_id is not None:
            existing.ingest_node_id = ingest_node_id
        session.add(
            StreamConnection(
                id=uuid7(),
                organization_id=key.organization_id,
                stream_session_id=existing.id,
                protocol=protocol,
                status=ConnectionStatus.ACTIVE,
                remote_ip=remote_ip,
                connected_at=now,
                media_offset_ms=existing.media_duration_ms,
            )
        )
        await session.flush()
        return existing

    occupied_slots: set[int] = set()
    for row in open_rows:
        if existing is not None and row.id == existing.id:
            continue
        marked = _marked_slot(row)
        if marked is None:
            marked = 0
        if row.ingest_node_id is None:
            occupied_slots.add(marked)
            continue
        node = await session.get(IngestNode, row.ingest_node_id)
        if node_occupies_live_slot(node.status if node is not None else None):
            occupied_slots.add(marked)
    if slot not in occupied_slots and len(occupied_slots) >= cap:
        raise ConflictError(
            "Tous les lives de votre offre sont déjà en cours.",
            code="concurrent_stream_limit",
        )

    stream = StreamSession(
        id=uuid7(),
        organization_id=key.organization_id,
        stream_key_id=key.id,
        ingest_node_id=ingest_node_id,
        status=StreamSessionStatus.LIVE,
        protocol=protocol,
        title=f"slot:{slot}",
        started_at=now,
        last_media_at=now,
    )
    session.add(stream)
    await session.flush()
    session.add(
        StreamConnection(
            id=uuid7(),
            organization_id=key.organization_id,
            stream_session_id=stream.id,
            protocol=protocol,
            status=ConnectionStatus.ACTIVE,
            remote_ip=remote_ip,
            connected_at=now,
            media_offset_ms=0,
        )
    )
    await session.flush()
    return stream


def analysis_bill_ms(
    *,
    reported_ms: int,
    size_bytes: int,
    frames: int,
    remaining_ms: int,
    window_ms: int,
) -> int:
    """Media time to charge for one analyzed segment, capped by the plan.

    A probe under 15s on a real buffer is not trusted: those files are the
    5-minute cuts whose duration atom is missing. Billing that probe left the
    meter stuck while every highlight in the file was still saved.
    """
    if reported_ms >= _UNTRUSTED_DURATION_MS:
        heard = min(reported_ms, window_ms)
    elif size_bytes >= _SUBSTANTIAL_SEGMENT_BYTES or frames > 0:
        heard = window_ms
    else:
        heard = 0
    if heard <= 0 or remaining_ms <= 0:
        return 0
    return min(heard, remaining_ms)


# Frame seeks are every 10s on-box. ≥6 stills ≈ a ≥50s cut — strong evidence the
# short probe is a broken duration atom, not a genuinely short file.
_LONG_SEGMENT_FRAME_HINT = 6


def analysis_media_ms(
    *,
    reported_ms: int,
    size_bytes: int,
    frames: int,
    window_ms: int,
) -> int:
    """Playable span used to window highlights (not billing).

    Billing may treat a short probe on a large file as a full window. Moment
    windows must not: stretching a 3s file to 60s freezes the last frame with
    no audio in Remotion. Inflate only when many frame seeks prove a long cut.
    """
    if reported_ms >= _UNTRUSTED_DURATION_MS:
        return min(reported_ms, window_ms)
    if frames >= _LONG_SEGMENT_FRAME_HINT:
        return window_ms
    if reported_ms > 0:
        return min(reported_ms, window_ms)
    if size_bytes >= _SUBSTANTIAL_SEGMENT_BYTES or frames > 0:
        return window_ms
    return 0


async def recording_session_for_gate(
    session: AsyncSession,
    *,
    key: StreamKey,
    slot: int = 0,
) -> StreamSession | None:
    """Session the spot may keep cutting. A gate poll is not proof of a publisher.

    Does not refresh ``last_media_at`` and does not resume an interrupted live.
    The segment loop calls this before every ffmpeg attempt, including after
    OBS has quit, and treating that poll as "en direct" left the dashboard up.

    A quota-paused session is reopened when the plan has time again, so the
    same live continues after an upgrade. A signal-lost close is not reopened
    here — only a real publisher (edge relay or publisher_ready) may do that.
    """
    rows = (
        await session.execute(
            select(StreamSession)
            .where(
                StreamSession.organization_id == key.organization_id,
                StreamSession.stream_key_id == key.id,
                StreamSession.status.in_(tuple(OPEN_SESSION_STATUSES)),
            )
            .order_by(StreamSession.created_at.desc())
        )
    ).scalars().all()

    def _slot(stream: StreamSession) -> int:
        title = stream.title or ""
        if not title.startswith("slot:"):
            return 0
        try:
            return int(title.split(":", 1)[1])
        except ValueError:
            return 0

    existing = next((row for row in rows if _slot(row) == slot), None)
    if existing is not None:
        if existing.status in (StreamSessionStatus.LIVE, StreamSessionStatus.PENDING):
            return existing
        return None
    if await admin_stop_hold(
        session, organization_id=key.organization_id, stream_key_id=key.id
    ):
        return None
    return await reopen_quota_paused_session(
        session,
        organization_id=key.organization_id,
        stream_key_id=key.id,
    )


def usage_charge_key(stream_id: uuid.UUID, storage_key: str) -> str:
    """One charge per stored segment file, not per sequence counter.

    The recorder can reuse a sequence number after a restart. Keying only on
    that number skipped the charge and still stored new highlights.
    """
    raw = f"session:{stream_id}:media:{storage_key}"
    if len(raw) <= 200:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"session:{stream_id}:media:{digest}"


async def ensure_session_for_publisher(
    session: AsyncSession,
    *,
    key: StreamKey,
    protocol: IngestProtocol,
    remote_ip: str | None,
    ingest_node_id: uuid.UUID | None = None,
    slot: int = 0,
    publisher_connected: bool = False,
) -> tuple[StreamSession, bool]:
    """Return the open session for this key, creating one when the publisher is still connected.

    A quota close or a missed disconnect can end the session while OBS stays
    on the edge. The dashboard only treats an open session as "en direct", so
    the next relay poll or publisher_ready must open a new one.

    When ``publisher_connected`` is true (edge relay-target / dedicated ready),
    OBS is still publishing — resume an interrupted live and refresh
    ``last_media_at`` so the stale closer does not mark the dashboard waiting.
    """
    existing = (
        await session.execute(
            select(StreamSession)
            .where(
                StreamSession.organization_id == key.organization_id,
                StreamSession.stream_key_id == key.id,
                StreamSession.status.in_(tuple(OPEN_SESSION_STATUSES)),
            )
            .order_by(StreamSession.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        title = existing.title or ""
        marked = int(title.split(":", 1)[1]) if title.startswith("slot:") else 0
        if marked != slot:
            existing = None
    if existing is not None:
        if ingest_node_id is not None and existing.ingest_node_id is None:
            existing.ingest_node_id = ingest_node_id
        if publisher_connected:
            if existing.status is StreamSessionStatus.INTERRUPTED:
                await resume_session(session, existing)
            else:
                existing.last_media_at = datetime.now(UTC)
            await session.flush()
        elif ingest_node_id is not None:
            await session.flush()
        return existing, False

    if await admin_stop_hold(
        session, organization_id=key.organization_id, stream_key_id=key.id
    ):
        raise PermissionDeniedError(
            "Ce live a été arrêté par un administrateur.",
            code="admin_stopped",
        )
    if publisher_connected and await reconnect_exhaust_hold(
        session, organization_id=key.organization_id, stream_key_id=key.id
    ):
        # Retries spent — stay disconnected until OBS publishes again (auth).
        raise PermissionDeniedError(
            "Reconnexion épuisée. Relancez la diffusion dans OBS.",
            code="reconnect_exhausted",
        )

    reopened = await reopen_quota_paused_session(
        session,
        organization_id=key.organization_id,
        stream_key_id=key.id,
        ingest_node_id=ingest_node_id,
    )
    if reopened is not None:
        # Same session the spot is already segmenting — do not start a second live.
        return reopened, False

    reopened = await reopen_publisher_held_session(
        session,
        organization_id=key.organization_id,
        stream_key_id=key.id,
        ingest_node_id=ingest_node_id,
    )
    if reopened is not None:
        return reopened, False

    created = await open_session_for_publish(
        session,
        key=key,
        protocol=protocol,
        remote_ip=remote_ip,
        ingest_node_id=ingest_node_id,
        slot=slot,
    )
    return created, True


async def admin_stop_hold(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    stream_key_id: uuid.UUID,
) -> bool:
    """True while a relay must not reopen a live an admin just stopped."""
    latest = (
        await session.execute(
            select(StreamSession)
            .where(
                StreamSession.organization_id == organization_id,
                StreamSession.stream_key_id == stream_key_id,
            )
            .order_by(StreamSession.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest is None or latest.end_reason is not StreamEndReason.ADMIN_STOPPED:
        return False
    if latest.status in OPEN_SESSION_STATUSES or latest.ended_at is None:
        return False
    ended = latest.ended_at if latest.ended_at.tzinfo else latest.ended_at.replace(tzinfo=UTC)
    return datetime.now(UTC) - ended < ADMIN_STOP_HOLD


async def reconnect_exhaust_hold(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    stream_key_id: uuid.UUID,
) -> bool:
    """True while edge/spot heartbeats must not invent a new live after retry budget."""
    latest = (
        await session.execute(
            select(StreamSession)
            .where(
                StreamSession.organization_id == organization_id,
                StreamSession.stream_key_id == stream_key_id,
            )
            .order_by(StreamSession.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest is None or not reconnect_exhausted(latest):
        return False
    if latest.status in OPEN_SESSION_STATUSES or latest.ended_at is None:
        return False
    ended = latest.ended_at if latest.ended_at.tzinfo else latest.ended_at.replace(tzinfo=UTC)
    return datetime.now(UTC) - ended < REOPEN_PUBLISHER_HELD_WITHIN


async def reopen_quota_paused_session(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    stream_key_id: uuid.UUID | None = None,
    ingest_node_id: uuid.UUID | None = None,
) -> StreamSession | None:
    """Continue the live that was closed only because the quota ran out.

    The spot keeps the same session id for its segment files. A new plan must
    resume cutting and analysis on that id while OBS is still publishing.
    """
    try:
        entitlement = await entitlements.get_entitlement(session, organization_id)
    except LookupError:
        return None
    if entitlement.quota.exhausted or entitlement.quota.remaining_ms <= 0:
        return None
    statement = (
        select(StreamSession)
        .where(
            StreamSession.organization_id == organization_id,
            StreamSession.status == StreamSessionStatus.COMPLETED,
            StreamSession.end_reason == StreamEndReason.QUOTA_EXHAUSTED,
        )
        .order_by(StreamSession.ended_at.desc())
        .limit(1)
    )
    if stream_key_id is not None:
        statement = statement.where(StreamSession.stream_key_id == stream_key_id)
    stream = (await session.execute(statement)).scalar_one_or_none()
    if stream is None:
        return None
    now = datetime.now(UTC)
    stream.status = StreamSessionStatus.LIVE
    stream.end_reason = None
    stream.ended_at = None
    stream.error_code = None
    stream.error_message = None
    stream.last_media_at = now
    if ingest_node_id is not None and stream.ingest_node_id is None:
        stream.ingest_node_id = ingest_node_id
    await session.flush()
    audit(
        session,
        "ingest.quota_resumed",
        actor_type=ActorType.SYSTEM,
        organization_id=organization_id,
        target_type="stream_session",
        target_id=stream.id,
        details={"via": "quota_restored"},
    )
    return stream


def reconnect_attempts(stream: StreamSession) -> int:
    if stream.error_code not in {_RECONNECT_ERROR, _RECONNECT_EXHAUSTED}:
        return 0
    try:
        return max(0, int(stream.error_message or "0"))
    except ValueError:
        return 0


def _set_reconnect_attempts(stream: StreamSession, attempts: int) -> None:
    stream.error_code = _RECONNECT_ERROR
    stream.error_message = str(max(0, attempts))


def clear_reconnect_attempts(stream: StreamSession) -> None:
    """Call when a real media buffer proves the live is healthy again."""
    if stream.error_code in {_RECONNECT_ERROR, _RECONNECT_EXHAUSTED}:
        stream.error_code = None
        stream.error_message = None


def reconnect_exhausted(stream: StreamSession) -> bool:
    return stream.error_code == _RECONNECT_EXHAUSTED


async def reopen_publisher_held_session(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    stream_key_id: uuid.UUID | None = None,
    ingest_node_id: uuid.UUID | None = None,
) -> StreamSession | None:
    """Resume a live soft-closed while OBS was still on the edge.

    Auth only fires on the first RTMP connect. After a stale closer or flap
    finalize, the edge relay / segment-gate must bring the same session back
    without waiting for OBS to reconnect — until reconnect attempts are spent.
    """
    try:
        entitlement = await entitlements.get_entitlement(session, organization_id)
    except LookupError:
        return None
    if entitlement.quota.exhausted or entitlement.quota.remaining_ms <= 0:
        return None
    cutoff = datetime.now(UTC) - REOPEN_PUBLISHER_HELD_WITHIN
    statement = (
        select(StreamSession)
        .where(
            StreamSession.organization_id == organization_id,
            StreamSession.status == StreamSessionStatus.COMPLETED,
            StreamSession.end_reason.in_(tuple(REOPENABLE_PUBLISHER_END_REASONS)),
            StreamSession.ended_at.is_not(None),
            StreamSession.ended_at >= cutoff,
        )
        .order_by(StreamSession.ended_at.desc())
        .limit(1)
    )
    if stream_key_id is not None:
        statement = statement.where(StreamSession.stream_key_id == stream_key_id)
    stream = (await session.execute(statement)).scalar_one_or_none()
    if stream is None:
        return None
    if reconnect_exhausted(stream):
        return None
    attempts = reconnect_attempts(stream) + 1
    if attempts > MAX_RECONNECT_ATTEMPTS:
        stream.error_code = _RECONNECT_EXHAUSTED
        stream.error_message = str(attempts)
        await session.flush()
        return None
    via = stream.end_reason.value if stream.end_reason else "publisher_held"
    now = datetime.now(UTC)
    stream.status = StreamSessionStatus.LIVE
    stream.end_reason = None
    stream.ended_at = None
    _set_reconnect_attempts(stream, attempts)
    stream.last_media_at = now
    if ingest_node_id is not None and stream.ingest_node_id is None:
        stream.ingest_node_id = ingest_node_id
    await session.flush()
    audit(
        session,
        "ingest.publisher_resumed",
        actor_type=ActorType.SYSTEM,
        organization_id=organization_id,
        target_type="stream_session",
        target_id=stream.id,
        details={"via": via, "reconnect_attempt": attempts},
    )
    return stream


async def continue_watch_broadcast(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    stream_key_id: uuid.UUID,
    slot: int,
) -> tuple[StreamSession | None, bool]:
    """Keep this slot's live open while the platform says the channel is on air.

    Returns ``(session, reopened)``. A still-open row is reused. A live that
    was soft-closed (signal lost, publisher flap, reconnect budget) is resumed
    on the same id so analysis and highlights continue. Admin stops and quota
    closes are left alone.
    """
    rows = (
        await session.execute(
            select(StreamSession)
            .where(
                StreamSession.organization_id == organization_id,
                StreamSession.stream_key_id == stream_key_id,
            )
            .order_by(StreamSession.created_at.desc())
            .limit(12)
        )
    ).scalars().all()
    stream = next((row for row in rows if session_slot(row) == slot), None)
    if stream is None:
        return None, False
    if stream.status in OPEN_SESSION_STATUSES:
        return stream, False
    if stream.end_reason not in REOPENABLE_PUBLISHER_END_REASONS:
        return None, False
    if stream.ended_at is None:
        return None, False
    ended = stream.ended_at if stream.ended_at.tzinfo else stream.ended_at.replace(tzinfo=UTC)
    if datetime.now(UTC) - ended > WATCH_REOPEN_WITHIN:
        return None, False
    try:
        entitlement = await entitlements.get_entitlement(session, organization_id)
    except LookupError:
        return None, False
    if entitlement.quota.exhausted or entitlement.quota.remaining_ms <= 0:
        return None, False
    now = datetime.now(UTC)
    via = stream.end_reason.value if stream.end_reason else "watch"
    stream.status = StreamSessionStatus.LIVE
    stream.end_reason = None
    stream.ended_at = None
    clear_reconnect_attempts(stream)
    await session.flush()
    audit(
        session,
        "ingest.watch_resumed",
        actor_type=ActorType.SYSTEM,
        organization_id=organization_id,
        target_type="stream_session",
        target_id=stream.id,
        details={"via": via, "slot": slot, "resumed_at": now.isoformat()},
    )
    return stream, True


async def interrupt_session(
    session: AsyncSession,
    stream: StreamSession,
    *,
    reason: StreamEndReason = StreamEndReason.PUBLISHER_ENDED,
) -> StreamSession:
    """Mark a brief publisher drop without completing the live.

    MediaMTX can fire runOnNotReady on encoder stalls / RTMP flaps while OBS
    is still live and the dedicated agent stays up. Keep the session open so
    the next publisher_ready / segment can resume billing & analysis — until
    reconnect attempts are exhausted, then mark disconnected.
    """
    if stream.status not in OPEN_SESSION_STATUSES:
        return stream
    attempts = reconnect_attempts(stream) + 1
    if attempts > MAX_RECONNECT_ATTEMPTS:
        return await close_session(
            session,
            stream,
            reason=reason,
            error_code=_RECONNECT_EXHAUSTED,
            error_message=str(attempts),
        )
    now = datetime.now(UTC)
    stream.status = StreamSessionStatus.INTERRUPTED
    stream.end_reason = None
    stream.ended_at = None
    _set_reconnect_attempts(stream, attempts)
    connections = (
        await session.execute(
            select(StreamConnection).where(
                StreamConnection.stream_session_id == stream.id,
                StreamConnection.status == ConnectionStatus.ACTIVE,
            )
        )
    ).scalars()
    for connection in connections:
        connection.status = ConnectionStatus.CLOSED
        connection.disconnected_at = now
        connection.disconnect_reason = reason.value
    await session.flush()
    return stream


async def resume_session(session: AsyncSession, stream: StreamSession) -> StreamSession:
    """Re-open an interrupted live when the publisher or a segment returns."""
    if stream.status is StreamSessionStatus.INTERRUPTED:
        if reconnect_exhausted(stream):
            return stream
        stream.status = StreamSessionStatus.LIVE
        stream.end_reason = None
        stream.ended_at = None
        stream.last_media_at = datetime.now(UTC)
        # Keep the attempt counter until a real media buffer arrives.
        await session.flush()
    return stream


async def close_session(
    session: AsyncSession,
    stream: StreamSession,
    *,
    reason: StreamEndReason,
    error_code: str | None = None,
    error_message: str | None = None,
) -> StreamSession:
    if stream.status not in OPEN_SESSION_STATUSES:
        return stream
    now = datetime.now(UTC)
    stream.status = (
        StreamSessionStatus.FAILED
        if reason is StreamEndReason.ERROR
        else StreamSessionStatus.COMPLETED
    )
    stream.end_reason = reason
    stream.ended_at = now
    stream.error_code = error_code
    stream.error_message = error_message
    connections = (
        await session.execute(
            select(StreamConnection).where(
                StreamConnection.stream_session_id == stream.id,
                StreamConnection.status == ConnectionStatus.ACTIVE,
            )
        )
    ).scalars()
    for connection in connections:
        connection.status = ConnectionStatus.CLOSED
        connection.disconnected_at = now
        connection.disconnect_reason = reason.value
    await session.flush()
    return stream


async def close_open_sessions(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    stream_key_id: uuid.UUID,
    reason: StreamEndReason,
    slot: int | None = None,
) -> list[StreamSession]:
    """Close open lives for this key so the dashboard does not stay on "en direct".

    ``slot`` limits the close to one simultaneous live. ``None`` closes every
    open session on the key (quota applies to the whole account).
    """
    rows = (
        await session.execute(
            select(StreamSession).where(
                StreamSession.organization_id == organization_id,
                StreamSession.stream_key_id == stream_key_id,
                StreamSession.status.in_(tuple(OPEN_SESSION_STATUSES)),
            )
        )
    ).scalars()
    closed: list[StreamSession] = []
    for stream in rows:
        if slot is not None:
            title = stream.title or ""
            marked = int(title.split(":", 1)[1]) if title.startswith("slot:") else 0
            if marked != slot:
                continue
        closed.append(await close_session(session, stream, reason=reason))
    return closed


async def close_stale_sessions(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID | None = None,
    older_than: timedelta = STALE_MEDIA_AFTER,
) -> list[StreamSession]:
    """Close open sessions with no media for `older_than` (missed disconnect)."""
    cutoff = datetime.now(UTC) - older_than
    last_activity = func.coalesce(
        StreamSession.last_media_at, StreamSession.started_at, StreamSession.created_at
    )
    statement = select(StreamSession).where(
        StreamSession.status.in_(tuple(OPEN_SESSION_STATUSES)),
        last_activity < cutoff,
    )
    if organization_id is not None:
        statement = statement.where(StreamSession.organization_id == organization_id)
    stale = list((await session.execute(statement)).scalars().all())
    held = await _watch_slots_still_on_air(session, stale)
    # One open row per slot that is still on air. Older rows from dead spots
    # were each counting as a concurrent live and blocking the next recorder.
    newest_held: dict[tuple[uuid.UUID, int], StreamSession] = {}
    for stream in stale:
        if stream.id not in held:
            continue
        key = (stream.organization_id, session_slot(stream))
        current = newest_held.get(key)
        stamp = stream.started_at or stream.created_at
        if current is None or stamp >= (current.started_at or current.created_at):
            newest_held[key] = stream
    from app.models.media import IngestNode
    from app.services.ingest_nodes import node_occupies_live_slot

    for stream in newest_held.values():
        if stream.ingest_node_id is None:
            continue
        node = await session.get(IngestNode, stream.ingest_node_id)
        if node is None or not node_occupies_live_slot(node.status):
            stream.ingest_node_id = None
    await session.flush()
    keep = {stream.id for stream in newest_held.values()}
    closed: list[StreamSession] = []
    for stream in stale:
        if stream.id in keep:
            # The platform still lists this channel as live. Missing segments
            # are a stuck pull, not the end of the broadcast — the watch poll
            # relaunches capture instead of flipping the dashboard to waiting.
            continue
        closed.append(
            await close_session(session, stream, reason=StreamEndReason.SIGNAL_LOST)
        )
    return closed


async def _watch_slots_still_on_air(
    session: AsyncSession, streams: list[StreamSession]
) -> set[uuid.UUID]:
    """Session ids whose watch slot was confirmed (or tentatively) still live."""
    if not streams:
        return set()
    from app.models.identity import OrganizationSettings
    from app.services.watch_poll import held_watch_slots

    org_ids = {stream.organization_id for stream in streams}
    rows = (
        await session.execute(
            select(OrganizationSettings).where(OrganizationSettings.organization_id.in_(org_ids))
        )
    ).scalars().all()
    by_org = {row.organization_id: held_watch_slots(row.preference_profile) for row in rows}
    keep: set[uuid.UUID] = set()
    for stream in streams:
        if session_slot(stream) in by_org.get(stream.organization_id, set()):
            keep.add(stream.id)
    return keep


async def record_processed_tick(
    session: AsyncSession,
    stream: StreamSession,
    *,
    processed_ms: int,
    media_end_ms: int | None = None,
    idempotency_key: str | None = None,
    touch_liveness: bool = True,
) -> entitlements.QuotaSnapshot:
    """Charge analyzed media time and stop once the plan threshold is reached.

    ``touch_liveness`` is for a publisher that is still sending media. Finished
    analysis arrives minutes later and must not keep a dead live on the dashboard.
    """
    entitlement = await entitlements.get_entitlement(session, stream.organization_id)
    before = entitlement.quota.consumed_ms
    bill = min(processed_ms, entitlement.quota.remaining_ms)
    if bill <= 0 or entitlement.quota.exhausted:
        if entitlement.quota.exhausted and stream.status in OPEN_SESSION_STATUSES:
            await close_session(session, stream, reason=StreamEndReason.QUOTA_EXHAUSTED)
        return entitlement.quota
    previous = stream.processed_ms
    snapshot = await entitlements.record_usage(
        session,
        organization_id=stream.organization_id,
        quantity_ms=bill,
        idempotency_key=idempotency_key
        or f"session:{stream.id}:analyzed:{previous}:{bill}",
        stream_session_id=stream.id,
        media_start_ms=previous,
        media_end_ms=previous + bill,
    )
    applied = snapshot.consumed_ms - before
    if applied <= 0:
        if snapshot.exhausted and stream.status in OPEN_SESSION_STATUSES:
            await close_session(session, stream, reason=StreamEndReason.QUOTA_EXHAUSTED)
        return snapshot
    stream.processed_ms = previous + applied
    stream.media_duration_ms = max(stream.media_duration_ms, previous + applied)
    if media_end_ms is not None:
        stream.media_duration_ms = max(stream.media_duration_ms, media_end_ms)
    if touch_liveness:
        stream.last_media_at = datetime.now(UTC)
    await session.flush()
    # Open analysis windows for each completed ~5 min slice of processed media.
    from app.services import analysis as analysis_service

    await analysis_service.schedule_windows_for_progress(
        session,
        stream,
        previous_processed_ms=previous,
        current_processed_ms=stream.processed_ms,
    )
    if snapshot.exhausted and stream.status in OPEN_SESSION_STATUSES:
        await close_session(session, stream, reason=StreamEndReason.QUOTA_EXHAUSTED)
    return snapshot


async def get_session_for_org(
    session: AsyncSession, organization_id: uuid.UUID, session_id: uuid.UUID
) -> StreamSession:
    stream = (
        await session.execute(
            select(StreamSession).where(
                StreamSession.id == session_id,
                StreamSession.organization_id == organization_id,
            )
        )
    ).scalar_one_or_none()
    if stream is None:
        raise NotFoundError("Live introuvable.", code="stream_not_found")
    return stream


async def list_recent_sessions(
    session: AsyncSession, organization_id: uuid.UUID, *, limit: int = 20
) -> list[StreamSession]:
    result = await session.execute(
        select(StreamSession)
        .where(StreamSession.organization_id == organization_id)
        .order_by(StreamSession.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars())
