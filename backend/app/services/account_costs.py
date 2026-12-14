"""Per-account infrastructure cost versus the subscription they actually pay.

Costs are estimates from metered usage and the public eu-north-1 list
(pricing version below), not the AWS invoice. Spot rates move. Shared speech
GPU time and the always-on edge are split by processed media; idle shared
capacity stays unallocated so one quiet month does not vanish from the total.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import BigInteger, cast, func, or_, select

from app.context import AppContext
from app.models.analysis import AnalysisJob
from app.models.billing import Plan, Subscription
from app.models.clips import Clip, StorageAsset
from app.models.enums import (
    AssetStatus,
    ClipStatus,
    IngestNodeStatus,
    SegmentStatus,
    SubscriptionStatus,
)
from app.models.identity import Organization, User
from app.models.media import IngestNode, MediaSegment, StreamSession
from app.services.asr_spot import ASR_NODE_NAME

# ECB euro reference rate, 10 December 2026: 1 EUR = 1.0855 USD.
USD_PER_EUR = Decimal("1.0855")
PRICING_VERSION = "2026-12-14-eu-north-1"
WINDOW = timedelta(days=30)
# In-use public IPv4, USD per hour (AWS, $0.005).
PUBLIC_IPV4_USD_PER_HOUR = Decimal("0.005")
# Shared OBS edge is on-demand t4g.small (production Terraform). Dedicated
# ingest spots and the speech GPU are spot.
EDGE_INSTANCE_TYPE = "t4g.small"
S3_GIB_MONTH_USD = Decimal("0.023")
S3_PUT_PER_THOUSAND_USD = Decimal("0.005")
# Remotion function is 2048 MB. Render wall time is not stored, so a render is
# priced as Lambda x86 for the clip's own duration.
LAMBDA_MEMORY_GB = Decimal("2")
LAMBDA_USD_PER_GB_SECOND = Decimal("0.0000166667")
LAMBDA_USD_PER_REQUEST = Decimal("0.0000002")
# global.openai.gpt-6-luna, Standard, short context. Long context (>272k input
# tokens) prices the whole request at the long-context rates.
LUNA_INPUT_PER_MILLION = Decimal("0.10")
LUNA_OUTPUT_PER_MILLION = Decimal("0.50")
LUNA_INPUT_LONG_PER_MILLION = Decimal("0.20")
LUNA_OUTPUT_LONG_PER_MILLION = Decimal("0.75")
LUNA_LONG_CONTEXT_TOKENS = 272_000
_GIB = Decimal(1024**3)
_MONTH_SECONDS = Decimal(30 * 24 * 3600)
_MILLION = Decimal(1_000_000)

# Linux shared tenancy, eu-north-1, AWS price list sampled 14 December 2026.
_ON_DEMAND_USD_PER_HOUR: dict[str, Decimal] = {
    "t4g.small": Decimal("0.0172"),
    "t4g.medium": Decimal("0.0344"),
    "t4g.large": Decimal("0.0688"),
    "t4g.xlarge": Decimal("0.1376"),
    "c6g.large": Decimal("0.0730"),
    "m7g.large": Decimal("0.0867"),
    "g4dn.xlarge": Decimal("0.558"),
}
_SPOT_USD_PER_HOUR: dict[str, Decimal] = {
    "t4g.small": Decimal("0.0037"),
    "t4g.medium": Decimal("0.0079"),
    "t4g.large": Decimal("0.0118"),
    "t4g.xlarge": Decimal("0.0242"),
    "c6g.large": Decimal("0.0159"),
    "m7g.large": Decimal("0.0249"),
    "g4dn.xlarge": Decimal("0.2008"),
}

_MRR_STATUSES = (
    SubscriptionStatus.ACTIVE,
    SubscriptionStatus.TRIALING,
    SubscriptionStatus.PAST_DUE,
)
_CATEGORY_ORDER = (
    "ingest_compute",
    "transcription",
    "llm",
    "storage",
    "storage_requests",
    "worker_compute",
    "other",
)
_STOPPED = (IngestNodeStatus.TERMINATED, IngestNodeStatus.LOST)


def hourly_usd(instance_type: str | None, *, spot: bool) -> Decimal:
    """List price for one hour. Unknown types fall back to the dedicated default."""
    table = _SPOT_USD_PER_HOUR if spot else _ON_DEMAND_USD_PER_HOUR
    key = (instance_type or "").strip() or "t4g.medium"
    if key in table:
        return table[key]
    return table["t4g.medium"]


def luna_usd(input_tokens: int, output_tokens: int) -> Decimal:
    """Global-profile GPT-6 Luna. Long context applies to the whole request."""
    inputs = max(0, input_tokens)
    outputs = max(0, output_tokens)
    if inputs > LUNA_LONG_CONTEXT_TOKENS:
        in_rate, out_rate = LUNA_INPUT_LONG_PER_MILLION, LUNA_OUTPUT_LONG_PER_MILLION
    else:
        in_rate, out_rate = LUNA_INPUT_PER_MILLION, LUNA_OUTPUT_PER_MILLION
    return (Decimal(inputs) * in_rate + Decimal(outputs) * out_rate) / _MILLION


def storage_usd(size_bytes: int, *, window_seconds: float) -> Decimal:
    """Current bytes priced as S3 Standard, prorated to the window."""
    if size_bytes <= 0 or window_seconds <= 0:
        return Decimal(0)
    months = Decimal(str(window_seconds)) / _MONTH_SECONDS
    return (Decimal(size_bytes) / _GIB) * S3_GIB_MONTH_USD * months


def eur_cents(usd: Decimal) -> int:
    if usd <= 0:
        return 0
    eur = usd / USD_PER_EUR
    return int((eur * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def usd_cents(usd: Decimal) -> int:
    if usd <= 0:
        return 0
    return int((usd * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _ex_vat_cents(gross_cents: int, vat_percent: Decimal) -> int:
    if gross_cents <= 0:
        return 0
    net = Decimal(gross_cents) * Decimal(100) / (Decimal(100) + vat_percent)
    return int(net.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _overlap_seconds(
    started: datetime | None,
    stopped: datetime | None,
    window_start: datetime,
    window_end: datetime,
) -> float:
    if started is None or stopped is None:
        return 0.0
    begin = max(started, window_start)
    end = min(stopped, window_end)
    if end <= begin:
        return 0.0
    return (end - begin).total_seconds()


def _add(
    bucket: dict[uuid.UUID, dict[str, Decimal]], org: uuid.UUID, category: str, amount: Decimal
) -> None:
    if amount <= 0:
        return
    slot = bucket.setdefault(org, {})
    slot[category] = slot.get(category, Decimal(0)) + amount


def _organization_of(node: IngestNode) -> uuid.UUID | None:
    if node.name == ASR_NODE_NAME:
        return None
    details = node.details if isinstance(node.details, dict) else {}
    raw = details.get("organization_id")
    if raw:
        try:
            return uuid.UUID(str(raw))
        except ValueError:
            pass
    prefix = "dedicated-"
    if node.name.startswith(prefix):
        candidate = node.name[len(prefix) : len(prefix) + 36]
        try:
            return uuid.UUID(candidate)
        except ValueError:
            return None
    return None


def _node_stopped(node: IngestNode, now: datetime) -> datetime:
    terminated = _utc(node.terminated_at)
    if terminated is not None:
        return terminated
    if node.status in _STOPPED:
        return (
            _utc(node.updated_at)
            or _utc(node.last_heartbeat_at)
            or _utc(node.launched_at)
            or now
        )
    return now


def _is_spot(node: IngestNode) -> bool:
    details = node.details if isinstance(node.details, dict) else {}
    if "spot" in details:
        return bool(details["spot"])
    return True


def _split(
    total: Decimal, weights: dict[uuid.UUID, int]
) -> tuple[dict[uuid.UUID, Decimal], Decimal]:
    """Split `total` by positive weights. No usage → the whole amount is unallocated."""
    if total <= 0:
        return {}, Decimal(0)
    positive = [(org, weight) for org, weight in weights.items() if weight > 0]
    mass = sum(weight for _, weight in positive)
    if mass <= 0:
        return {}, total
    allocated: dict[uuid.UUID, Decimal] = {}
    running = Decimal(0)
    for index, (org, weight) in enumerate(positive):
        if index == len(positive) - 1:
            share = total - running
        else:
            share = (total * Decimal(weight) / Decimal(mass)).quantize(
                Decimal("0.00000001"), rounding=ROUND_HALF_UP
            )
            running += share
        if share > 0:
            allocated[org] = share
    return allocated, Decimal(0)


def _categories(amounts: dict[str, Decimal]) -> tuple[list[dict[str, Any]], int, int]:
    items: list[dict[str, Any]] = []
    eur_total = 0
    usd_total = 0
    for category in _CATEGORY_ORDER:
        usd = amounts.get(category, Decimal(0))
        if usd <= 0:
            continue
        eur = eur_cents(usd)
        raw = usd_cents(usd)
        if eur == 0 and raw == 0:
            continue
        items.append({"category": category, "cost_eur_cents": eur, "cost_usd_cents": raw})
        eur_total += eur
        usd_total += raw
    return items, eur_total, usd_total


def _render_usd(duration_ms: int, renders: int) -> Decimal:
    seconds = Decimal(max(0, duration_ms)) / Decimal(1000)
    compute = LAMBDA_MEMORY_GB * seconds * LAMBDA_USD_PER_GB_SECOND
    return compute + Decimal(renders) * LAMBDA_USD_PER_REQUEST


async def list_account_costs(
    ctx: AppContext,
    *,
    limit: int,
    cursor: uuid.UUID | None,
    search: str | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    end = now or datetime.now(UTC)
    start = end - WINDOW
    window_seconds = (end - start).total_seconds()
    vat = Decimal(str(ctx.settings.vat_rate_percent))
    edge_on = bool((ctx.settings.ingest_public_host or "").strip())

    async with ctx.db.system_tx() as session:
        accounts = await _load_accounts(session)
        nodes = await _load_nodes(session, start, end)
        processed = await _processed_ms(session, start, end)
        llm_rows = await _llm_rows(session, start, end)
        stored = await _stored_bytes(session)
        puts = await _put_counts(session, start, end)
        renders = await _render_rows(session, start, end)

    costs: dict[uuid.UUID, dict[str, Decimal]] = {}
    unallocated: dict[str, Decimal] = {}

    for node in nodes:
        seconds = _overlap_seconds(_utc(node.launched_at), _node_stopped(node, end), start, end)
        if seconds <= 0:
            continue
        rate = hourly_usd(node.instance_type, spot=_is_spot(node)) + PUBLIC_IPV4_USD_PER_HOUR
        amount = (Decimal(str(seconds)) / Decimal(3600)) * rate
        org = _organization_of(node)
        if node.name == ASR_NODE_NAME:
            shares, idle = _split(amount, processed)
            for org_id, share in shares.items():
                _add(costs, org_id, "transcription", share)
            unallocated["transcription"] = unallocated.get("transcription", Decimal(0)) + idle
            continue
        if org is None:
            unallocated["ingest_compute"] = unallocated.get("ingest_compute", Decimal(0)) + amount
            continue
        _add(costs, org, "ingest_compute", amount)

    if edge_on:
        edge_hours = Decimal(str(window_seconds)) / Decimal(3600)
        edge_rate = hourly_usd(EDGE_INSTANCE_TYPE, spot=False) + PUBLIC_IPV4_USD_PER_HOUR
        edge_amount = edge_hours * edge_rate
        shares, idle = _split(edge_amount, processed)
        for org_id, share in shares.items():
            _add(costs, org_id, "other", share)
        if idle > 0:
            unallocated["other"] = unallocated.get("other", Decimal(0)) + idle

    for org_id, cost_usd, inputs, outputs in llm_rows:
        amount = cost_usd if cost_usd > 0 else luna_usd(inputs, outputs)
        _add(costs, org_id, "llm", amount)

    for org_id, size in stored.items():
        _add(costs, org_id, "storage", storage_usd(size, window_seconds=window_seconds))

    for org_id, count in puts.items():
        _add(
            costs,
            org_id,
            "storage_requests",
            Decimal(count) / Decimal(1000) * S3_PUT_PER_THOUSAND_USD,
        )

    for org_id, duration_ms, count in renders:
        _add(costs, org_id, "worker_compute", _render_usd(duration_ms, count))

    rows = [
        _account_row(account, costs.get(account["organization_id"], {}), vat)
        for account in accounts
    ]
    # Orgs that spent after the subscription row was gone still belong on the list.
    known = {row["organization_id"] for row in rows}
    for org_id, amounts in costs.items():
        if org_id in known:
            continue
        rows.append(
            _account_row(
                {
                    "organization_id": org_id,
                    "organization_name": "",
                    "owner_email": None,
                    "plan_code": None,
                    "plan_name": None,
                    "mrr_cents": 0,
                    "currency": "eur",
                },
                amounts,
                vat,
            )
        )

    visible = rows
    if search:
        needle = search.lower()
        visible = [row for row in rows if needle in (row["owner_email"] or "").lower()]
    visible.sort(
        key=lambda row: (
            row["margin_eur_cents"],
            -row["cost_eur_cents"],
            str(row["organization_id"]),
        )
    )

    if cursor is not None:
        visible = _after_cursor(visible, cursor)
    page = visible[:limit]
    next_cursor = page[-1]["organization_id"] if len(visible) > limit and page else None

    summary = _summary(rows, unallocated)
    return {
        "range_start": start,
        "range_end": end,
        "currency": "eur",
        "pricing_version": PRICING_VERSION,
        "usd_per_eur": str(USD_PER_EUR),
        "vat_rate_percent": float(vat),
        "is_estimate": True,
        "summary": summary,
        "items": page,
        "next_cursor": next_cursor,
    }


def _after_cursor(rows: list[dict[str, Any]], cursor: uuid.UUID) -> list[dict[str, Any]]:
    for index, row in enumerate(rows):
        if row["organization_id"] == cursor:
            return rows[index + 1 :]
    return []


def _account_row(
    account: dict[str, Any], amounts: dict[str, Decimal], vat: Decimal
) -> dict[str, Any]:
    categories, cost_eur, cost_usd = _categories(amounts)
    mrr = int(account["mrr_cents"])
    net = _ex_vat_cents(mrr, vat)
    margin = net - cost_eur
    if net <= 0:
        ratio = None
    else:
        ratio = int(
            (Decimal(cost_eur) * 10000 / Decimal(net)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
    return {
        **account,
        "mrr_cents": mrr,
        "mrr_ex_vat_cents": net,
        "cost_eur_cents": cost_eur,
        "cost_usd_cents": cost_usd,
        "margin_eur_cents": margin,
        "cost_to_mrr_bps": ratio,
        "categories": categories,
    }


def _summary(rows: list[dict[str, Any]], unallocated: dict[str, Decimal]) -> dict[str, Any]:
    idle_categories, idle_eur, idle_usd = _categories(unallocated)
    mrr = sum(int(row["mrr_cents"]) for row in rows)
    net = sum(int(row["mrr_ex_vat_cents"]) for row in rows)
    attributed_eur = sum(int(row["cost_eur_cents"]) for row in rows)
    attributed_usd = sum(int(row["cost_usd_cents"]) for row in rows)
    over = sum(
        1
        for row in rows
        if row["cost_eur_cents"] > row["mrr_ex_vat_cents"] and row["cost_eur_cents"] > 0
    )
    paying = sum(1 for row in rows if row["mrr_cents"] > 0)
    return {
        "mrr_cents": mrr,
        "mrr_ex_vat_cents": net,
        "attributed_cost_eur_cents": attributed_eur,
        "attributed_cost_usd_cents": attributed_usd,
        "unallocated_cost_eur_cents": idle_eur,
        "unallocated_cost_usd_cents": idle_usd,
        "total_cost_eur_cents": attributed_eur + idle_eur,
        "total_cost_usd_cents": attributed_usd + idle_usd,
        "margin_eur_cents": net - (attributed_eur + idle_eur),
        "paying_subscribers": paying,
        "accounts": len(rows),
        "accounts_over_mrr": over,
        "unallocated": idle_categories,
    }


async def _load_accounts(session: Any) -> list[dict[str, Any]]:
    statement = (
        select(
            Organization,
            User.email,
            Plan.code,
            Plan.name,
            Plan.price_cents,
            Plan.currency,
            Subscription.status,
        )
        .join(User, User.id == Organization.owner_user_id)
        .outerjoin(
            Subscription,
            (Subscription.organization_id == Organization.id) & Subscription.ended_at.is_(None),
        )
        .outerjoin(Plan, Plan.id == Subscription.plan_id)
    )
    loaded = (await session.execute(statement)).all()
    rows: list[dict[str, Any]] = []
    for org, email, code, name, price, currency, status in loaded:
        paying = (
            status in _MRR_STATUSES
            and price is not None
            and int(price) > 0
            and (currency or "eur").lower() == "eur"
        )
        rows.append(
            {
                "organization_id": org.id,
                "organization_name": org.name,
                "owner_email": email,
                "plan_code": code,
                "plan_name": name,
                "mrr_cents": int(price) if paying else 0,
                "currency": "eur",
            }
        )
    return rows


async def _load_nodes(session: Any, start: datetime, end: datetime) -> list[IngestNode]:
    statement = select(IngestNode).where(
        IngestNode.launched_at.is_not(None),
        IngestNode.launched_at < end,
        or_(IngestNode.terminated_at.is_(None), IngestNode.terminated_at > start),
    )
    return list((await session.scalars(statement)).all())


async def _processed_ms(session: Any, start: datetime, end: datetime) -> dict[uuid.UUID, int]:
    started = func.coalesce(StreamSession.started_at, StreamSession.created_at)
    statement = (
        select(
            StreamSession.organization_id,
            func.coalesce(func.sum(StreamSession.processed_ms), 0),
        )
        .where(
            started < end,
            or_(StreamSession.ended_at.is_(None), StreamSession.ended_at > start),
        )
        .group_by(StreamSession.organization_id)
    )
    return {org_id: int(total) for org_id, total in (await session.execute(statement)).all()}


async def _llm_rows(
    session: Any, start: datetime, end: datetime
) -> list[tuple[uuid.UUID, Decimal, int, int]]:
    occurred = func.coalesce(AnalysisJob.finished_at, AnalysisJob.created_at)
    diagnostics = AnalysisJob.details["diagnostics"]
    inputs = func.coalesce(
        AnalysisJob.input_tokens,
        cast(diagnostics["input_tokens"].astext, BigInteger),
        0,
    )
    outputs = func.coalesce(
        AnalysisJob.output_tokens,
        cast(diagnostics["output_tokens"].astext, BigInteger),
        0,
    )
    statement = select(AnalysisJob.organization_id, AnalysisJob.cost_usd, inputs, outputs).where(
        occurred >= start, occurred < end
    )
    rows = []
    for org_id, cost, input_tokens, output_tokens in (await session.execute(statement)).all():
        rows.append((org_id, Decimal(cost or 0), int(input_tokens or 0), int(output_tokens or 0)))
    return rows


async def _stored_bytes(session: Any) -> dict[uuid.UUID, int]:
    totals: dict[uuid.UUID, int] = {}
    assets = (
        select(StorageAsset.organization_id, func.coalesce(func.sum(StorageAsset.size_bytes), 0))
        .where(StorageAsset.status == AssetStatus.AVAILABLE, StorageAsset.deleted_at.is_(None))
        .group_by(StorageAsset.organization_id)
    )
    segments = (
        select(MediaSegment.organization_id, func.coalesce(func.sum(MediaSegment.size_bytes), 0))
        .where(MediaSegment.status == SegmentStatus.AVAILABLE, MediaSegment.deleted_at.is_(None))
        .group_by(MediaSegment.organization_id)
    )
    for statement in (assets, segments):
        for org_id, size in (await session.execute(statement)).all():
            totals[org_id] = totals.get(org_id, 0) + int(size or 0)
    return totals


async def _put_counts(session: Any, start: datetime, end: datetime) -> dict[uuid.UUID, int]:
    totals: dict[uuid.UUID, int] = {}
    queries = (
        select(StorageAsset.organization_id, func.count())
        .where(StorageAsset.created_at >= start, StorageAsset.created_at < end)
        .group_by(StorageAsset.organization_id),
        select(MediaSegment.organization_id, func.count())
        .where(MediaSegment.created_at >= start, MediaSegment.created_at < end)
        .group_by(MediaSegment.organization_id),
    )
    for statement in queries:
        for org_id, count in (await session.execute(statement)).all():
            totals[org_id] = totals.get(org_id, 0) + int(count or 0)
    return totals


async def _render_rows(
    session: Any, start: datetime, end: datetime
) -> list[tuple[uuid.UUID, int, int]]:
    statement = (
        select(
            Clip.organization_id,
            func.coalesce(func.sum(Clip.end_ms - Clip.start_ms), 0),
            func.count(),
        )
        .where(
            Clip.created_at >= start,
            Clip.created_at < end,
            Clip.status.in_((ClipStatus.READY, ClipStatus.FAILED)),
        )
        .group_by(Clip.organization_id)
    )
    return [
        (org_id, int(duration or 0), int(count or 0))
        for org_id, duration, count in (await session.execute(statement)).all()
    ]
