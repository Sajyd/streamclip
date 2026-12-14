"""Per-account infrastructure cost compared with actual MRR."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx

from app.context import AppContext
from app.core.ids import uuid7
from app.models.analysis import AnalysisJob
from app.models.clips import StorageAsset
from app.models.enums import (
    AnalysisJobKind,
    AssetKind,
    AssetStatus,
    IngestNodeKind,
    IngestNodeStatus,
    JobStatus,
    StreamSessionStatus,
)
from app.models.media import IngestNode, StreamSession
from app.services.account_costs import (
    PUBLIC_IPV4_USD_PER_HOUR,
    eur_cents,
    hourly_usd,
    luna_usd,
    storage_usd,
)
from tests.helpers import API, error_code, register
from tests.test_admin import _set_role
from tests.test_billing import _subscribe

WINDOW_SECONDS = timedelta(days=30).total_seconds()


def test_luna_long_context_prices_the_whole_request() -> None:
    short = luna_usd(1_000, 2_000)
    assert short == (Decimal("0.10") * 1000 + Decimal("0.50") * 2000) / Decimal(1_000_000)
    long = luna_usd(272_001, 10)
    assert long == (Decimal("0.20") * 272_001 + Decimal("0.75") * 10) / Decimal(1_000_000)


async def test_account_cost_is_compared_with_actual_mrr(
    client: httpx.AsyncClient, ctx: AppContext, fake_stripe
) -> None:
    admin = await register(client, email="costs-admin@example.com")
    await _set_role(ctx, admin, "admin")
    creator = await register(client, email="costs-creator@example.com")
    await _subscribe(client, fake_stripe, creator, plan="pro")
    stranger = await register(client)

    now = datetime.now(UTC).replace(microsecond=0)
    launched = now - timedelta(hours=10)
    async with ctx.db.system_tx() as session:
        stream = StreamSession(
            id=uuid7(),
            organization_id=creator.organization_id,
            status=StreamSessionStatus.COMPLETED,
            processing_profile="standard",
            started_at=launched,
            ended_at=now - timedelta(minutes=1),
            processed_ms=0,
        )
        session.add(stream)
        await session.flush()
        session.add(
            IngestNode(
                id=uuid7(),
                name=f"dedicated-{creator.organization_id}-cost",
                kind=IngestNodeKind.DEDICATED,
                status=IngestNodeStatus.TERMINATED,
                region="eu-north-1",
                instance_type="t4g.medium",
                launched_at=launched,
                terminated_at=now - timedelta(minutes=1),
                details={"spot": True, "organization_id": str(creator.organization_id)},
            )
        )
        session.add(
            AnalysisJob(
                id=uuid7(),
                organization_id=creator.organization_id,
                stream_session_id=stream.id,
                kind=AnalysisJobKind.MULTIMODAL_ANALYSIS,
                status=JobStatus.SUCCEEDED,
                input_tokens=1_000_000,
                output_tokens=200_000,
                cost_usd=Decimal(0),
                finished_at=now - timedelta(minutes=1),
            )
        )
        session.add(
            StorageAsset(
                id=uuid7(),
                organization_id=creator.organization_id,
                kind=AssetKind.CLIP_VIDEO,
                status=AssetStatus.AVAILABLE,
                bucket="clips",
                key=f"costs/{creator.organization_id}.mp4",
                content_type="video/mp4",
                size_bytes=1024**3,
            )
        )

    # The node stops one minute before `now`, so the overlap is 9h59m.
    elapsed = timedelta(hours=10) - timedelta(minutes=1)
    billed_hours = Decimal(str(elapsed.total_seconds())) / Decimal(3600)
    ingest = (hourly_usd("t4g.medium", spot=True) + PUBLIC_IPV4_USD_PER_HOUR) * billed_hours
    expected = {
        "ingest_compute": eur_cents(ingest),
        "llm": eur_cents(luna_usd(1_000_000, 200_000)),
        "storage": eur_cents(storage_usd(1024**3, window_seconds=WINDOW_SECONDS)),
    }

    denied = await client.get(f"{API}/admin/costs", headers=stranger.headers)
    assert denied.status_code == 403 and error_code(denied) == "admin_required"

    response = await client.get(
        f"{API}/admin/costs?search=costs-creator@example.com", headers=admin.headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["is_estimate"] is True
    assert body["pricing_version"] == "2026-12-14-eu-north-1"
    assert body["summary"]["mrr_cents"] >= 9900
    item = body["items"][0]
    assert item["owner_email"] == "costs-creator@example.com"
    assert item["mrr_cents"] == 9900
    assert item["mrr_ex_vat_cents"] == 8250
    by_category = {row["category"]: row["cost_eur_cents"] for row in item["categories"]}
    assert by_category == expected
    assert item["cost_eur_cents"] == sum(expected.values())
    assert item["margin_eur_cents"] == 8250 - item["cost_eur_cents"]
    assert item["cost_to_mrr_bps"] is not None and 0 < item["cost_to_mrr_bps"] < 10_000
