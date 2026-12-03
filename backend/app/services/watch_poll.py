"""Poll saved Streamlink URLs without EC2; boot or tear down spots from the result.

Paste-time sync and the minute cron share this path:
- ping platforms with ``live_probe`` (HTTP / public APIs only)
- if live → ensure the dedicated spot is up
- if offline → close watch sessions and schedule idle terminate
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import PermissionDeniedError
from app.models.enums import StreamEndReason
from app.models.identity import OrganizationSettings
from app.services import ingest_nodes
from app.services import ingest as ingest_service
from app.services.ingest_slots import read_slots
from app.services.live_probe import is_live
from app.tasks.queue import enqueue

log = structlog.get_logger(__name__)

# How often each org is eligible for a background ping.
# Keep this low enough that ~1000 watch orgs rotate within a couple of minutes
# when the cron drains every minute (batch size below).
POLL_EVERY = timedelta(minutes=2)
# Cap work per cron tick so the serverless drain stays under the time budget.
# Probes are HTTP-only (no EC2); ensure_node is enqueued, not run inline.
MAX_ORGS_PER_TICK = 200


def _watch_slots(profile: dict[str, Any] | None) -> list[dict[str, str]]:
    return [
        slot
        for slot in read_slots(profile)
        if slot.get("mode") == "watch" and (slot.get("channel") or slot.get("stream_url"))
    ]


def _any_slot_live(slots: list[dict[str, str]]) -> bool | None:
    """True if any watch slot is live; False if all probed offline; None if unknown."""
    saw_false = False
    for slot in slots:
        result = is_live(
            platform=slot.get("platform") or "twitch",
            channel=slot.get("channel") or "",
            stream_url=slot.get("stream_url") or "",
        )
        if result is True:
            return True
        if result is False:
            saw_false = True
        else:
            # Ambiguous probe — do not start or stop on this pass.
            return None
    return False if saw_false or slots else None


async def _has_open_session(session: AsyncSession, organization_id: uuid.UUID) -> bool:
    return (await ingest_service.count_open_sessions(session, organization_id)) > 0


async def sync_organization_watch(
    session: AsyncSession,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    force_probe: bool = False,
    relaunch_if_starting: bool = False,
) -> dict[str, Any]:
    """Ping one org's watch URLs and start/stop EC2 accordingly.

    ``relaunch_if_starting`` is for paste/URL changes so user-data picks up the
    new STREAM_URL before boot. Background polls never relaunch a warm box.
    """
    row = await session.get(OrganizationSettings, organization_id)
    if row is None:
        return {"status": "missing", "live": None}
    profile = dict(row.preference_profile or {})
    slots = _watch_slots(profile)
    if not slots:
        return {"status": "no_watch", "live": None}

    live = _any_slot_live(slots)
    now = datetime.now(UTC)
    profile["watch_polled_at"] = now.isoformat()
    profile["watch_last_live"] = live
    row.preference_profile = profile
    await session.flush()

    if live is None:
        return {"status": "unknown", "live": None}

    open_live = await _has_open_session(session, organization_id)
    active_nodes = await ingest_nodes.list_active_dedicated_nodes(session, organization_id)

    if live is True:
        try:
            await ingest_nodes.assert_can_go_live(session, organization_id)
        except PermissionDeniedError as exc:
            return {"status": "blocked", "live": True, "code": getattr(exc, "code", None)}
        key = await ingest_service.get_active_key(session, organization_id)
        if key is None:
            return {"status": "no_key", "live": True}
        if relaunch_if_starting and active_nodes:
            await ingest_nodes.relaunch_for_watch_source(
                session, settings, organization_id=organization_id
            )
        await enqueue(
            session,
            "ingest.ensure_node",
            {"organization_id": str(organization_id)},
            queue="ingest",
            organization_id=organization_id,
            idempotency_key=f"ensure-node-watch:{organization_id}:{now.strftime('%Y%m%d%H%M')}",
        )
        return {"status": "starting" if not open_live else "already_live", "live": True}

    # Offline: end watch-driven lives and let idle terminate reclaim the spot.
    kicks: list[ingest_nodes.PublisherKick] = []
    closed = 0
    if open_live:
        key = await ingest_service.get_active_key(session, organization_id)
        if key is not None:
            ended = await ingest_service.close_open_sessions(
                session,
                organization_id=organization_id,
                stream_key_id=key.id,
                reason=StreamEndReason.SIGNAL_LOST,
            )
            closed = len(ended)
        kicks = await ingest_nodes.schedule_idle_termination(
            session, organization_id=organization_id, margin=timedelta(minutes=1)
        )
    elif active_nodes:
        # Spot warm but never published (streamer never came online / already left).
        kicks = await ingest_nodes.schedule_idle_termination(
            session, organization_id=organization_id, margin=timedelta(seconds=30)
        )
    return {
        "status": "stopped" if closed or kicks else "idle",
        "live": False,
        "closed": closed,
        "kicks": len(kicks),
        "_kicks": kicks,
    }


async def poll_watch_sources(ctx: Any) -> dict[str, int]:
    """Background sweep: ping a batch of orgs with a saved watch URL."""
    now = datetime.now(UTC)
    cutoff = (now - POLL_EVERY).isoformat()
    started = stopped = skipped = unknown = 0
    kicks: list[ingest_nodes.PublisherKick] = []
    batch = 0

    async with ctx.db.system_tx() as session:
        rows = list(
            (
                await session.execute(select(OrganizationSettings).limit(2000))
            ).scalars().all()
        )
        candidates: list[OrganizationSettings] = []
        for row in rows:
            profile = dict(row.preference_profile or {})
            if not _watch_slots(profile):
                continue
            polled = str(profile.get("watch_polled_at") or "")
            if polled and polled > cutoff:
                skipped += 1
                continue
            candidates.append(row)
        candidates.sort(
            key=lambda row: str((row.preference_profile or {}).get("watch_polled_at") or "")
        )
        batch = min(len(candidates), MAX_ORGS_PER_TICK)
        for row in candidates[:MAX_ORGS_PER_TICK]:
            result = await sync_organization_watch(
                session,
                ctx.settings,
                organization_id=row.organization_id,
                force_probe=True,
                relaunch_if_starting=False,
            )
            status = result.get("status")
            if status in {"starting", "already_live"}:
                started += 1
            elif status == "stopped":
                stopped += 1
            elif status == "unknown":
                unknown += 1
            kicks.extend(result.get("_kicks") or [])

    ingest_nodes.kick_publishers(ctx.settings, kicks)
    log.info(
        "watch_poll_tick",
        started=started,
        stopped=stopped,
        skipped=skipped,
        unknown=unknown,
        batch=batch,
    )
    return {
        "started": started,
        "stopped": stopped,
        "skipped": skipped,
        "unknown": unknown,
        "batch": batch,
    }
