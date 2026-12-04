"""Poll saved Streamlink URLs without EC2; boot or tear down spots from the result.

Paste-time sync and the minute cron share this path:
- ping platforms with ``live_probe`` (HTTP / public APIs only)
- if a slot is live → ensure that slot's dedicated spot is up
- if a slot is offline → close that slot's watch sessions and idle-terminate its spot

Each configured live is independent: probes and ensure_node tasks run per slot
so multiple lives can detect and boot at the same time.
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


def _watch_slots(profile: dict[str, Any] | None) -> list[tuple[int, dict[str, str]]]:
    """Indexed watch slots that have a channel or URL to probe."""
    out: list[tuple[int, dict[str, str]]] = []
    for index, slot in enumerate(read_slots(profile)):
        if slot.get("mode") != "watch":
            continue
        if not (slot.get("channel") or slot.get("stream_url")):
            continue
        out.append((index, slot))
    return out


def _probe_slot(slot: dict[str, str]) -> bool | None:
    return is_live(
        platform=slot.get("platform") or "twitch",
        channel=slot.get("channel") or "",
        stream_url=slot.get("stream_url") or "",
    )


async def sync_organization_watch(
    session: AsyncSession,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    force_probe: bool = False,
    relaunch_if_starting: bool = False,
) -> dict[str, Any]:
    """Ping one org's watch URLs and start/stop each slot's EC2 independently.

    ``relaunch_if_starting`` is for paste/URL changes so user-data picks up the
    new STREAM_URL before boot. Background polls never relaunch a warm box.
    """
    _ = force_probe  # callers may force; probes are always fresh here
    row = await session.get(OrganizationSettings, organization_id)
    if row is None:
        return {"status": "missing", "live": None}
    profile = dict(row.preference_profile or {})
    slots = _watch_slots(profile)
    if not slots:
        return {"status": "no_watch", "live": None}

    now = datetime.now(UTC)
    live_slots: list[int] = []
    offline_slots: list[int] = []
    unknown = False
    for index, slot in slots:
        result = _probe_slot(slot)
        if result is True:
            live_slots.append(index)
        elif result is False:
            offline_slots.append(index)
        else:
            unknown = True

    any_live = bool(live_slots) or None
    if not live_slots and offline_slots and not unknown:
        any_live = False
    elif unknown and not live_slots:
        any_live = None

    profile["watch_polled_at"] = now.isoformat()
    profile["watch_last_live"] = any_live
    profile["watch_live_slots"] = live_slots
    row.preference_profile = profile
    await session.flush()

    if unknown and not live_slots and not offline_slots:
        return {"status": "unknown", "live": None}

    kicks: list[ingest_nodes.PublisherKick] = []
    closed = 0
    starting = 0
    already = 0

    if live_slots:
        try:
            await ingest_nodes.assert_can_go_live(session, organization_id)
        except PermissionDeniedError as exc:
            return {"status": "blocked", "live": True, "code": getattr(exc, "code", None)}
        key = await ingest_service.get_active_key(session, organization_id)
        if key is None:
            return {"status": "no_key", "live": True}

        if relaunch_if_starting:
            for index in live_slots:
                await ingest_nodes.relaunch_for_watch_source(
                    session, settings, organization_id=organization_id, slot=index
                )

        minute = now.strftime("%Y%m%d%H%M")
        for index in live_slots:
            open_for_slot = await ingest_service.count_open_sessions(
                session, organization_id, slot=index
            )
            await enqueue(
                session,
                "ingest.ensure_node",
                {"organization_id": str(organization_id), "slot": index},
                queue="ingest",
                organization_id=organization_id,
                idempotency_key=f"ensure-node-watch:{organization_id}:{index}:{minute}",
            )
            if open_for_slot:
                already += 1
            else:
                starting += 1

    key = await ingest_service.get_active_key(session, organization_id)
    for index in offline_slots:
        if key is not None:
            ended = await ingest_service.close_open_sessions(
                session,
                organization_id=organization_id,
                stream_key_id=key.id,
                reason=StreamEndReason.SIGNAL_LOST,
                slot=index,
            )
            closed += len(ended)
        kicks.extend(
            await ingest_nodes.schedule_idle_termination(
                session,
                organization_id=organization_id,
                margin=timedelta(minutes=1) if closed else timedelta(seconds=30),
                slot=index,
            )
        )

    if live_slots:
        status = "starting" if starting else "already_live"
        return {
            "status": status,
            "live": True,
            "live_slots": live_slots,
            "starting": starting,
            "already_live": already,
            "closed": closed,
            "kicks": len(kicks),
            "_kicks": kicks,
        }

    if unknown:
        return {
            "status": "unknown",
            "live": None,
            "closed": closed,
            "kicks": len(kicks),
            "_kicks": kicks,
        }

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
