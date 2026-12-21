"""Paid render callbacks, per-live selection and customer-visible publication errors."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select

from app.context import AppContext
from app.core.ids import uuid7
from app.models.clips import Clip, ClipVersion, SocialPublication, StorageAsset
from app.models.enums import (
    ClipStatus,
    ClipVersionStatus,
    EventCategory,
    IngestProtocol,
    PublicationStatus,
    SocialPlatform,
    StreamSessionStatus,
    TaskStatus,
)
from app.models.media import StreamSession
from app.models.system import Task
from app.services import clip_render, entitlements, social, social_upload
from app.tasks.queue import run_due_tasks
from tests.helpers import API, Account, register


async def paid_creator(client: httpx.AsyncClient, ctx: AppContext) -> Account:
    """Register a paid tenant with real database rows and fake provider credentials."""
    account = await register(client)
    async with ctx.db.system_tx() as session:
        subscription = await entitlements.current_subscription(session, account.organization_id)
        plan = await entitlements.get_plan_by_code(session, "business")
        assert subscription and plan
        subscription.plan_id = plan.id
        for platform in SocialPlatform:
            await social.upsert_account(
                session,
                ctx.settings,
                organization_id=account.organization_id,
                user_id=account.user_id,
                platform=platform,
                external_account_id=f"{platform.value}-id",
                display_name=f"{platform.value} creator",
                access_token=f"{platform.value}-access",
                refresh_token=None if platform is SocialPlatform.INSTAGRAM else "refresh",
                scopes={
                    SocialPlatform.YOUTUBE: list(social_upload.YOUTUBE_PERMISSIONS),
                    SocialPlatform.INSTAGRAM: list(social_upload.INSTAGRAM_PERMISSIONS),
                    SocialPlatform.TIKTOK: ["user.info.basic", "video.publish"],
                }[platform],
                expires_at=datetime.now(UTC) + timedelta(days=30),
            )
    return account


async def render_clip(ctx: AppContext, account: Account, *, slot: int = 0) -> tuple[UUID, UUID]:
    """Seed a live and a pending render, then submit the successful callback."""
    org = account.organization_id
    stream_id, clip_id, version_id = uuid7(), uuid7(), uuid7()
    key = f"tenants/{org}/clips/{clip_id}/{version_id}.mp4"
    async with ctx.db.system_tx() as session:
        session.add(
            StreamSession(
                id=stream_id,
                organization_id=org,
                status=StreamSessionStatus.LIVE,
                title=f"slot:{slot}",
                protocol=IngestProtocol.RTMP,
            )
        )
        await session.flush()
        session.add(
            Clip(
                id=clip_id,
                organization_id=org,
                stream_session_id=stream_id,
                status=ClipStatus.RENDERING,
                category=EventCategory.PUNCHLINE,
                title="Moment fort",
                start_ms=0,
                end_ms=60_000,
                score=Decimal("0.9"),
                current_version_id=version_id,
            )
        )
        await session.flush()
        session.add(
            ClipVersion(
                id=version_id,
                organization_id=org,
                clip_id=clip_id,
                status=ClipVersionStatus.RENDERING,
                version=1,
                start_ms=0,
                end_ms=60_000,
                duration_ms=60_000,
                render_settings={"storage_key": key, "input_props": {"showWatermark": False}},
            )
        )
    assert ctx.storage is not None
    await ctx.storage.put_object(key, b"video", content_type="video/mp4")
    await clip_render.complete_render(
        ctx, clip_id=clip_id, version_id=version_id, status="ready", size_bytes=5, error=None
    )
    return clip_id, version_id


async def test_paid_render_queues_once_and_leaves_tiktok_choices_to_creator(
    client: httpx.AsyncClient, ctx: AppContext
) -> None:
    account = await paid_creator(client, ctx)
    armed = await client.put(
        f"{API}/social/auto-publish",
        headers=account.headers,
        json={"platforms": ["youtube", "tiktok", "instagram"]},
    )
    assert armed.status_code == 200, armed.text
    clip_id, version_id = await render_clip(ctx, account, slot=2)
    await clip_render.complete_render(
        ctx, clip_id=clip_id, version_id=version_id, status="ready", size_bytes=5, error=None
    )
    async with ctx.db.system_tx() as session:
        assert len((await session.scalars(select(StorageAsset))).all()) == 1
        pubs = (await session.scalars(select(SocialPublication))).all()
        assert len(pubs) == 3
        assert all(p.clip_id == clip_id and p.clip_version_id == version_id for p in pubs)
        assert {p.platform: p.status for p in pubs} == {
            SocialPlatform.YOUTUBE: PublicationStatus.QUEUED,
            SocialPlatform.INSTAGRAM: PublicationStatus.QUEUED,
            SocialPlatform.TIKTOK: PublicationStatus.MANUAL_REQUIRED,
        }
        tiktok = next(p for p in pubs if p.platform is SocialPlatform.TIKTOK)
        assert tiktok.privacy is None
        assert not tiktok.post_options
        assert tiktok.last_error and "TikTok" in tiktok.last_error
        tasks = (await session.scalars(select(Task).where(Task.queue == "social"))).all()
        assert len(tasks) == 2
        assert all(t.kind == "social.publish" and t.status is TaskStatus.QUEUED for t in tasks)
        assert {t.payload["publication_id"] for t in tasks} == {
            str(p.id) for p in pubs if p.platform is not SocialPlatform.TIKTOK
        }


async def test_per_live_selection_survives_source_save_and_overrides_defaults(
    client: httpx.AsyncClient, ctx: AppContext
) -> None:
    account = await paid_creator(client, ctx)
    armed = await client.put(
        f"{API}/social/auto-publish",
        headers=account.headers,
        json={"platforms": ["youtube", "instagram"]},
    )
    assert armed.status_code == 200, armed.text
    sources = {
        "slots": [
            {"mode": "rtmp", "platform": "kick", "channel": channel}
            for channel in ("one", "two", "three")
        ]
    }
    saved = await client.put(f"{API}/ingest/source", headers=account.headers, json=sources)
    assert saved.status_code == 200, saved.text
    for slot, platforms in [(1, []), (2, ["instagram"])]:
        choice = await client.put(
            f"{API}/ingest/slots/{slot}/auto-publish",
            headers=account.headers,
            json={"platforms": platforms},
        )
        assert choice.status_code == 200, choice.text
    saved = await client.put(f"{API}/ingest/source", headers=account.headers, json=sources)
    assert saved.status_code == 200, saved.text
    first, _ = await render_clip(ctx, account, slot=0)
    await render_clip(ctx, account, slot=1)
    third, _ = await render_clip(ctx, account, slot=2)
    async with ctx.db.system_tx() as session:
        pubs = (await session.scalars(select(SocialPublication))).all()
        assert len(pubs) == 3
        assert {(p.clip_id, p.platform) for p in pubs} == {
            (first, SocialPlatform.YOUTUBE),
            (first, SocialPlatform.INSTAGRAM),
            (third, SocialPlatform.INSTAGRAM),
        }


async def test_manual_error_reaches_clip_calendar_and_social_account(
    client: httpx.AsyncClient, ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = await paid_creator(client, ctx)
    armed = await client.put(
        f"{API}/social/auto-publish", headers=account.headers, json={"platforms": ["youtube"]}
    )
    assert armed.status_code == 200, armed.text
    clip_id, _ = await render_clip(ctx, account)
    reason = "Autorisation YouTube révoquée. Reconnectez le compte."

    async def reject_upload(_settings: object, **kwargs: object) -> None:
        assert kwargs["platform"] is SocialPlatform.YOUTUBE
        assert kwargs["video_bytes"] == b"video"
        raise social_upload.UploadManualRequired(reason)

    monkeypatch.setattr(social_upload, "upload_clip", reject_upload)
    result = await run_due_tasks(ctx, worker="social-test", queues=["social"], max_tasks=1)
    assert result == {"succeeded": 1, "retried": 0, "dead": 0}

    clips = await client.get(f"{API}/clips", headers=account.headers)
    assert clips.status_code == 200, clips.text
    clip = clips.json()["items"][0]
    assert clip["id"] == str(clip_id)
    assert clip["status"] == "ready"
    publication = clip["publications"][0]
    assert publication["platform"] == "youtube"
    assert publication["status"] == "manual_required"
    assert publication["last_error"] == reason
    assert publication["has_remote_post"] is False

    calendar = await client.get(f"{API}/social/publications", headers=account.headers)
    assert calendar.status_code == 200, calendar.text
    assert calendar.json()["items"][0]["last_error"] == reason

    accounts = await client.get(f"{API}/social/accounts", headers=account.headers)
    assert accounts.status_code == 200, accounts.text
    assert {row["platform"]: row["last_error"] for row in accounts.json()["items"]} == {
        "youtube": reason,
        "tiktok": None,
        "instagram": None,
    }

    # A failed authorization never reached the upload endpoint. The user can
    # retry immediately, but a second click must not queue an extra transfer.
    path = f"{API}/clips/{clip_id}/publish"
    body = {"platforms": ["youtube"]}
    retry = await client.post(path, headers=account.headers, json=body)
    assert retry.status_code == 200, retry.text
    duplicate = await client.post(path, headers=account.headers, json=body)
    assert duplicate.status_code == 409
    async with ctx.db.system_tx() as session:
        task = (
            await session.scalars(
                select(Task).where(Task.queue == "social", Task.status == TaskStatus.QUEUED)
            )
        ).one()
        assert task.payload["publication_id"] == retry.json()["publication_ids"][0]


async def test_tiktok_review_is_replaced_only_after_an_explicit_choice(
    client: httpx.AsyncClient, ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = await paid_creator(client, ctx)
    saved = await client.put(
        f"{API}/social/auto-publish", headers=account.headers, json={"platforms": ["tiktok"]}
    )
    assert saved.status_code == 200, saved.text
    clip_id, _ = await render_clip(ctx, account)
    path = f"{API}/clips/{clip_id}/publish"
    missing = await client.post(path, headers=account.headers, json={"platforms": ["tiktok"]})
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "tiktok_form_required"

    async def creator(token: str) -> social_upload.TikTokCreatorInfo:
        assert token == "tiktok-access"
        return social_upload.TikTokCreatorInfo(
            nickname="Creator",
            username="creator",
            avatar_url="",
            privacy_level_options=["SELF_ONLY", "PUBLIC_TO_EVERYONE"],
            comment_disabled=False,
            duet_disabled=True,
            stitch_disabled=True,
            max_video_post_duration_sec=90,
            can_post=True,
            block_reason=None,
        )

    monkeypatch.setattr(social_upload, "query_tiktok_creator", creator)
    body = {
        "platforms": ["tiktok"],
        "tiktok": {"title": "Approved", "privacy_level": "SELF_ONLY", "allow_comment": True},
    }
    approved = await client.post(path, headers=account.headers, json=body)
    assert approved.status_code == 200, approved.text
    duplicate = await client.post(path, headers=account.headers, json=body)
    assert duplicate.status_code == 409
    async with ctx.db.system_tx() as session:
        publication = (await session.scalars(select(SocialPublication))).one()
        assert publication.privacy == "SELF_ONLY"
        assert publication.post_options and publication.post_options["allow_comment"] is True
        assert publication.post_options["consented"] is True
        assert publication.status is PublicationStatus.QUEUED
        task = (await session.scalars(select(Task).where(Task.queue == "social"))).one()
        assert task.payload["publication_id"] == str(publication.id)


async def test_render_can_recover_if_enqueue_fails(
    client: httpx.AsyncClient, ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.tasks import queue

    account = await paid_creator(client, ctx)
    saved = await client.put(
        f"{API}/social/auto-publish", headers=account.headers, json={"platforms": ["youtube"]}
    )
    assert saved.status_code == 200, saved.text

    async def unavailable(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Queue unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(queue, "enqueue", unavailable)
        with pytest.raises(RuntimeError, match="Queue unavailable"):
            await render_clip(ctx, account)
    async with ctx.db.system_tx() as session:
        clip = (await session.scalars(select(Clip))).one()
        assert clip.status is ClipStatus.RENDERING
        assert clip.current_version_id
        assert not (await session.scalars(select(SocialPublication))).all()
        assert not (await session.scalars(select(StorageAsset))).all()
        clip_id, version_id = clip.id, clip.current_version_id
    await clip_render.complete_render(
        ctx, clip_id=clip_id, version_id=version_id, status="ready", size_bytes=5, error=None
    )
    async with ctx.db.system_tx() as session:
        publication = (await session.scalars(select(SocialPublication))).one()
        task = (await session.scalars(select(Task).where(Task.queue == "social"))).one()
        assert task.payload["publication_id"] == str(publication.id)
