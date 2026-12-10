"""Poll saved Streamlink URLs without EC2; boot or tear down spots from the result.

Paste-time sync and the minute cron share this path:
- ping platforms with ``live_probe`` (HTTP / public APIs only)
- if a slot is live → keep that live open and ensure its spot is capturing
- if a slot is offline twice in a row → close it and idle-terminate its spot
- one failed probe, or a stall while the channel is still live, does not end it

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
from app.models.enums import IngestNodeStatus, StreamEndReason
from app.models.identity import OrganizationSettings
from app.services import ingest as ingest_service
from app.services import ingest_nodes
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
# One missed or flaky "offline" answer must not end a broadcast. Two in a row do.
OFFLINE_CLOSES_AFTER = 2
# A healthy watch live stores a segment about every 5 minutes. Longer silence
# while the platform is still live means Streamlink or ffmpeg is stuck.
CAPTURE_STALL = timedelta(minutes=15)
# Don't replace the spot on every poll while a relaunch is still booting.
RELAUNCH_COOLDOWN = timedelta(minutes=10)
# Dashboard stale-closer keeps a watch live open this long after the last probe
# that still treated the slot as on air.
HOLD_FRESH = timedelta(minutes=15)


def _slot_identity(slot: dict[str, str]) -> tuple[str, str, str, str]:
    return (
        slot.get("mode") or "",
        slot.get("platform") or "",
        (slot.get("channel") or "").strip().lower(),
        (slot.get("stream_url") or "").strip().lower(),
    )


async def release_dropped_slots(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    profile: dict[str, Any],
    previous: list[dict[str, str]],
    saved: list[dict[str, str]],
) -> list[ingest_nodes.PublisherKick]:
    """Stop polling lives the user removed or replaced.

    Kept lives stay in order and move down when a tab is deleted. A replaced
    URL (the single-live edit) closes the old broadcast so the next sync
    follows only the new address.
    """
    from sqlalchemy import select

    from app.models.enums import StreamEndReason
    from app.models.media import StreamSession
    from app.services.ingest import OPEN_SESSION_STATUSES, close_session, session_slot

    prev_ids = [_slot_identity(slot) for slot in previous]
    next_ids = [_slot_identity(slot) for slot in saved]
    used: set[int] = set()
    mapping: list[tuple[int, int]] = []
    for new_index, ident in enumerate(next_ids):
        if not any(ident):
            continue
        for old_index, old_ident in enumerate(prev_ids):
            if old_index in used or old_ident != ident:
                continue
            used.add(old_index)
            if old_index != new_index:
                mapping.append((old_index, new_index))
            break
    dropped = [index for index, ident in enumerate(prev_ids) if index not in used and any(ident)]
    if not dropped and not mapping:
        return []

    key = await ingest_service.get_active_key(session, organization_id)
    if key is not None and (dropped or mapping):
        rows = list(
            (
                await session.execute(
                    select(StreamSession).where(
                        StreamSession.organization_id == organization_id,
                        StreamSession.stream_key_id == key.id,
                        StreamSession.status.in_(tuple(OPEN_SESSION_STATUSES)),
                    )
                )
            ).scalars().all()
        )
        moved = {old: new for old, new in mapping}
        for stream in rows:
            marked = session_slot(stream)
            if marked in dropped:
                await close_session(session, stream, reason=StreamEndReason.USER_STOPPED)
            elif marked in moved:
                stream.title = f"slot:{moved[marked]}"
        await session.flush()

    kicks: list[ingest_nodes.PublisherKick] = []
    for index in dropped:
        kicks.extend(
            await ingest_nodes.schedule_idle_termination(
                session,
                organization_id=organization_id,
                margin=timedelta(seconds=30),
                slot=index,
            )
        )

    if dropped or mapping:
        nodes = await ingest_nodes.list_active_dedicated_nodes(session, organization_id)
        moved = {old: new for old, new in mapping}
        for node in nodes:
            details = dict(node.details or {})
            marked = int(details.get("slot") or 0)
            if marked in dropped:
                details["slot"] = -(marked + 1)
                node.details = details
            elif marked in moved:
                details["slot"] = moved[marked]
                node.details = details
        await session.flush()

    streaks = _offline_streaks(profile)
    kept = {str(new): streaks[str(old)] for old, new in mapping if str(old) in streaks}
    for old in used:
        new = next((n for o, n in mapping if o == old), old)
        if old == new and str(old) in streaks:
            kept[str(new)] = streaks[str(old)]
    profile["watch_offline_streak"] = kept
    if not _watch_slots({"ingest_slots": saved}):
        profile["watch_hold_slots"] = []
        profile["watch_live_slots"] = []
        profile["watch_last_live"] = False
        profile["watch_offline_streak"] = {}
    return kicks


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


def _as_slot_set(raw: Any) -> set[int]:
    if not isinstance(raw, list):
        return set()
    slots: set[int] = set()
    for item in raw:
        if isinstance(item, int):
            slots.add(item)
        elif isinstance(item, str) and item.isdigit():
            slots.add(int(item))
    return slots


def _parse_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def held_watch_slots(profile: dict[str, Any] | None, *, now: datetime | None = None) -> set[int]:
    """Slots the last probes still treat as on air (confirmed live, or one blip).

    A stale profile does not hold: if the cron stops, the media timeout can
    still end the session.
    """
    data = profile or {}
    polled = _parse_iso(data.get("watch_polled_at"))
    if polled is None:
        return set()
    current = now or datetime.now(UTC)
    if current - polled > HOLD_FRESH:
        return set()
    held = _as_slot_set(data.get("watch_hold_slots"))
    if held:
        return held
    return _as_slot_set(data.get("watch_live_slots"))


def _offline_streaks(profile: dict[str, Any]) -> dict[str, int]:
    raw = profile.get("watch_offline_streak")
    if not isinstance(raw, dict):
        return {}
    streaks: dict[str, int] = {}
    for key, value in raw.items():
        try:
            streaks[str(key)] = max(0, int(value))
        except (TypeError, ValueError):
            continue
    return streaks


def _aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment


def _capture_quiet(stream: Any, now: datetime) -> bool:
    last = _aware(stream.last_media_at) or _aware(stream.started_at) or _aware(stream.created_at)
    if last is None:
        return True
    return now - last >= CAPTURE_STALL


def _relaunch_cooled(node: Any, now: datetime) -> bool:
    raw = (node.details or {}).get("watch_source_relaunch")
    stamped = _parse_iso(raw)
    if stamped is None:
        return True
    return now - stamped >= RELAUNCH_COOLDOWN


def _node_age(node: Any, now: datetime) -> timedelta | None:
    launched = _aware(getattr(node, "launched_at", None)) or _aware(
        getattr(node, "created_at", None)
    )
    if launched is None:
        return None
    return now - launched


def _slot_needs_relaunch(node: Any, stream: Any, now: datetime) -> bool:
    """Replace a warm spot only after capture has actually stalled.

    RunInstances marks the row READY before cloud-init finishes, and an extra
    live slot is a new row with no relaunch stamp. A missing session during
    that boot is not a stall — killing it here loops forever and the channel
    never publishes.
    """
    if node is None or not _relaunch_cooled(node, now):
        return False
    if node.status not in (IngestNodeStatus.READY, IngestNodeStatus.DRAINING):
        return False
    if stream is not None:
        return _capture_quiet(stream, now)
    age = _node_age(node, now)
    return age is not None and age >= CAPTURE_STALL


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
    new STREAM_URL before boot. A background poll relaunches a warm box only
    when this slot is still live on the platform and capture has stalled.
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
    previous_hold = held_watch_slots(profile, now=now)
    streaks = _offline_streaks(profile)
    live_slots: list[int] = []
    offline_slots: list[int] = []
    hold_slots: list[int] = []
    unknown = False
    for index, slot in slots:
        result = _probe_slot(slot)
        key_s = str(index)
        if result is True:
            streaks.pop(key_s, None)
            live_slots.append(index)
            hold_slots.append(index)
        elif result is False:
            streaks[key_s] = streaks.get(key_s, 0) + 1
            if streaks[key_s] >= OFFLINE_CLOSES_AFTER:
                offline_slots.append(index)
            else:
                # First offline answer can be a platform glitch. Keep cutting.
                hold_slots.append(index)
        else:
            unknown = True
            if index in previous_hold:
                hold_slots.append(index)

    any_live: bool | None
    if live_slots or hold_slots:
        any_live = True
    elif offline_slots and not unknown:
        any_live = False
    else:
        any_live = None

    profile["watch_polled_at"] = now.isoformat()
    profile["watch_last_live"] = any_live
    profile["watch_live_slots"] = live_slots
    profile["watch_hold_slots"] = hold_slots
    profile["watch_offline_streak"] = streaks
    row.preference_profile = profile
    await session.flush()

    if unknown and not live_slots and not offline_slots and not hold_slots:
        return {"status": "unknown", "live": None}

    kicks: list[ingest_nodes.PublisherKick] = []
    closed = 0
    starting = 0
    already = 0

    if live_slots:
        try:
            await ingest_nodes.assert_can_go_live(session, organization_id)
        except PermissionDeniedError as exc:
            # Don't pin a dead broadcast on the dashboard once the plan can't run.
            profile["watch_hold_slots"] = [i for i in hold_slots if i not in live_slots]
            profile["watch_live_slots"] = []
            profile["watch_last_live"] = bool(profile["watch_hold_slots"])
            row.preference_profile = profile
            await session.flush()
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
        nodes = await ingest_nodes.list_active_dedicated_nodes(session, organization_id)
        for index in live_slots:
            stream, reopened = await ingest_service.continue_watch_broadcast(
                session,
                organization_id=organization_id,
                stream_key_id=key.id,
                slot=index,
            )
            node = next(
                (
                    item
                    for item in nodes
                    if int((item.details or {}).get("slot") or 0) == index
                ),
                None,
            )
            # A warm box does not fire publish-auth again. If Streamlink
            # stopped delivering segments, replace it so capture resumes.
            # A spot that has not published yet is still booting.
            admin_hold = await ingest_service.admin_stop_hold(
                session, organization_id=organization_id, stream_key_id=key.id
            )
            needs_relaunch = (
                not relaunch_if_starting
                and not admin_hold
                and _slot_needs_relaunch(node, stream, now)
            )
            if needs_relaunch:
                await ingest_nodes.relaunch_for_watch_source(
                    session, settings, organization_id=organization_id, slot=index
                )
                if stream is not None:
                    # Boot takes a few minutes. Don't let the stale closer
                    # (or the next poll) treat that gap as another stall.
                    stream.last_media_at = now
                    await session.flush()
            await enqueue(
                session,
                "ingest.ensure_node",
                {"organization_id": str(organization_id), "slot": index},
                queue="ingest",
                organization_id=organization_id,
                idempotency_key=f"ensure-node-watch:{organization_id}:{index}:{minute}",
            )
            if stream is not None and not reopened and not needs_relaunch:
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

    if live_slots or (hold_slots and not offline_slots):
        status = "starting" if starting else "already_live"
        return {
            "status": status,
            "live": True,
            "live_slots": live_slots,
            "hold_slots": hold_slots,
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
