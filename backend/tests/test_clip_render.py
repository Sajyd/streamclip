"""Export a highlight through the Remotion site, then show it in Clips."""

from __future__ import annotations

import hashlib
import hmac
import json
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.context import AppContext
from app.core import release
from app.core.ids import uuid7
from app.models.clips import Clip, ClipVersion
from app.models.enums import IngestProtocol, MembershipRole, PlatformRole, StreamSessionStatus
from app.models.media import StreamSession
from app.services import clip_render
from app.services.auth import Principal
from tests.helpers import API, FakeStorage, error_code, register

HOOK_SECRET = "ingest-hook-render-secret-32chars"
RENDER_SECRET = "render-site-secret-32chars-value"


async def _seed_highlight(client: httpx.AsyncClient, ctx: AppContext) -> tuple[object, UUID]:
    monkey_secret = SecretStr(HOOK_SECRET)
    ctx.settings.ingest_hook_secret = monkey_secret
    account = await register(client, email=f"render-{uuid7().hex[:8]}@example.com")
    async with ctx.db.system_tx() as session:
        stream = StreamSession(
            id=uuid7(),
            organization_id=account.organization_id,
            status=StreamSessionStatus.LIVE,
            protocol=IngestProtocol.RTMP,
            processing_profile="standard",
        )
        session.add(stream)
        await session.flush()
        stream_id = stream.id
    posted = await client.post(
        f"{API}/ingest/hooks/segment-analysis",
        headers={"x-streamclip-ingest-secret": HOOK_SECRET},
        json={
            "stream_session_id": str(stream_id),
            "sequence": 0,
            "storage_key": f"tmp/lives/{stream_id}/seg_0000.mp4",
            "size_bytes": 5_000_000,
            "frames": 12,
            "model": "us.openai.gpt-6-luna",
            "provider": "onbox",
            "transcript_text": "moment fort",
            "transcript_words": [{"text": "moment", "start_ms": 1000, "end_ms": 1500}],
            "moments": [
                {
                    "start_ms": 10_000,
                    "end_ms": 70_000,
                    "score": 0.9,
                    "title": "A exporter",
                    "description": "Vertical",
                    "hashtags": ["#live"],
                    "category": "punchline",
                    "words": [{"text": "moment", "start_ms": 1000, "end_ms": 1500}],
                    "camera": {"detected": True, "x": 1600, "y": 220},
                }
            ],
        },
    )
    assert posted.status_code == 200, posted.text
    listed = await client.get(f"{API}/highlights", headers=account.headers)
    assert listed.status_code == 200
    return account, UUID(listed.json()["items"][0]["id"])


@pytest.mark.asyncio
async def test_export_starts_remotion_and_callback_makes_the_clip_downloadable(
    client: httpx.AsyncClient,
    ctx: AppContext,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(release, "INGEST_KEYS_AVAILABLE", True)
    account, highlight_id = await _seed_highlight(client, ctx)
    ctx.settings.remotion_render_url = "https://render.test"
    ctx.settings.remotion_render_secret = SecretStr(RENDER_SECRET)
    ctx.settings.remotion_function_name = None
    ctx.settings.remotion_serve_url = None
    seen: dict[str, object] = {}

    async def fake_post(url: str, secret: str, payload: dict) -> None:
        seen["url"] = url
        seen["secret"] = secret
        seen["payload"] = payload

    monkeypatch.setattr(clip_render, "post_render_job", fake_post)

    started = await client.post(
        f"{API}/highlights/{highlight_id}/render",
        headers=account.headers,
        json={"gameplay_fit": "width"},
    )
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["created"] is True
    assert body["status"] == "rendering"
    payload = seen["payload"]
    assert isinstance(payload, dict)
    assert payload["composition"] == "ViralHighlight"
    assert payload["input_props"]["gameplayFit"] == "width"
    assert payload["input_props"]["showWatermark"] is True
    assert payload["input_props"]["src"].startswith("https://storage.test/")

    again = await client.post(
        f"{API}/highlights/{highlight_id}/render",
        headers=account.headers,
        json={"gameplay_fit": "height"},
    )
    assert again.status_code == 200
    assert again.json()["created"] is False
    assert again.json()["clip_id"] == body["clip_id"]

    denied = await client.post(
        f"{API}/clips/render-callback",
        json={
            "clip_id": body["clip_id"],
            "version_id": payload["version_id"],
            "status": "ready",
        },
    )
    assert denied.status_code == 401
    assert error_code(denied) == "invalid_render_secret"

    missing = await client.post(
        f"{API}/clips/render-callback",
        headers={"x-streamclip-render-secret": RENDER_SECRET},
        json={
            "clip_id": body["clip_id"],
            "version_id": payload["version_id"],
            "status": "ready",
            "size_bytes": 12,
        },
    )
    assert missing.status_code == 503
    assert error_code(missing) == "render_output_missing"

    async with ctx.db.system_tx() as session:
        version = (
            await session.execute(
                select(ClipVersion).where(ClipVersion.clip_id == UUID(body["clip_id"]))
            )
        ).scalar_one()
        output_key = version.render_settings["storage_key"]
    storage.objects[output_key] = b"mp4-bytes"

    done = await client.post(
        f"{API}/clips/render-callback",
        headers={"x-streamclip-render-secret": RENDER_SECRET},
        json={
            "clip_id": body["clip_id"],
            "version_id": payload["version_id"],
            "status": "ready",
            "size_bytes": len(b"mp4-bytes"),
        },
    )
    assert done.status_code == 200, done.text

    clips = await client.get(f"{API}/clips", headers=account.headers)
    assert clips.status_code == 200
    item = clips.json()["items"][0]
    assert item["id"] == body["clip_id"]
    assert item["status"] == "ready"
    assert item["download_available"] is True
    assert item["title"] == "A exporter"

    highlights = await client.get(f"{API}/highlights", headers=account.headers)
    listed = highlights.json()["items"][0]
    assert listed["clip_status"] == "ready"
    assert listed["clip_id"] == body["clip_id"]


@pytest.mark.asyncio
async def test_auto_render_uses_saved_highlight_layout(
    client: httpx.AsyncClient,
    ctx: AppContext,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(release, "INGEST_KEYS_AVAILABLE", True)
    account, highlight_id = await _seed_highlight(client, ctx)
    ctx.settings.remotion_render_url = "https://render.test"
    ctx.settings.remotion_render_secret = SecretStr(RENDER_SECRET)
    ctx.settings.remotion_function_name = None
    ctx.settings.remotion_serve_url = None
    seen: dict[str, object] = {}

    async def fake_post(url: str, secret: str, payload: dict) -> None:
        seen["url"] = url
        seen["secret"] = secret
        seen["payload"] = payload

    monkeypatch.setattr(clip_render, "post_render_job", fake_post)
    saved = await client.put(
        f"{API}/highlights/default-style",
        headers=account.headers,
        json={
            "gameplay_fit": "width",
            "gameplay_scale": 1.4,
            "gameplay_offset_x": 12,
            "gameplay_offset_y": -8,
            "camera_scale": 1.25,
            "camera_offset_x": -6,
            "camera_offset_y": 4,
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["saved"] is True

    principal = Principal(
        user_id=account.user_id,
        organization_id=account.organization_id,
        session_id=account.session_id,
        platform_role=PlatformRole.USER,
        membership_role=MembershipRole.OWNER,
        email_verified=True,
    )
    assert ctx.storage is storage
    started = await clip_render.start_highlight_render(ctx, principal, highlight_id)
    assert started.created is True
    payload = seen["payload"]
    assert isinstance(payload, dict)
    props = payload["input_props"]
    assert props["gameplayFit"] == "width"
    assert props["gameplayScale"] == 1.4
    assert props["gameplayOffsetX"] == 12.0
    assert props["gameplayOffsetY"] == -8.0
    assert props["cameraScale"] == 1.25
    assert props["cameraOffsetX"] == -6.0
    assert props["cameraOffsetY"] == 4.0


@pytest.mark.asyncio
async def test_lambda_render_webhook_copies_the_mp4(
    client: httpx.AsyncClient,
    ctx: AppContext,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(release, "INGEST_KEYS_AVAILABLE", True)
    account, highlight_id = await _seed_highlight(client, ctx)
    ctx.settings.remotion_function_name = clip_render.FUNCTION_NAME
    ctx.settings.remotion_serve_url = clip_render.SERVE_URL
    ctx.settings.remotion_render_secret = SecretStr(RENDER_SECRET)
    seen: dict[str, object] = {}

    def fake_invoke(_settings: object, payload: dict) -> dict:
        seen["payload"] = payload
        return {"type": "success", "renderId": "abc", "bucketName": "remotionlambda-eunorth1-r576im5dr8"}

    async def fake_copy(_ctx: AppContext, url: str, output_key: str) -> int:
        seen["url"] = url
        body = b"mp4-bytes"
        await storage.put_object(output_key, body, content_type="video/mp4")
        return len(body)

    monkeypatch.setattr(clip_render, "invoke_lambda", fake_invoke)
    monkeypatch.setattr(clip_render, "copy_lambda_output", fake_copy)

    started = await client.post(
        f"{API}/highlights/{highlight_id}/render",
        headers=account.headers,
        json={"gameplay_fit": "height"},
    )
    assert started.status_code == 200, started.text
    payload = seen["payload"]
    assert isinstance(payload, dict)
    assert payload["type"] == "start"
    assert payload["version"] == "4.0.314"
    assert payload["serveUrl"] == clip_render.SERVE_URL
    assert payload["deleteAfter"] is None
    assert payload["outName"]["bucketName"] == ctx.settings.s3_bucket
    assert "/clips/" in payload["outName"]["key"]
    assert payload["outName"]["key"].endswith(".mp4")
    custom = payload["webhook"]["customData"]

    webhook = {
        "type": "success",
        "outputFile": "https://s3.eu-north-1.amazonaws.com/remotionlambda-eunorth1-r576im5dr8/renders/abc/out.mp4",
        "customData": custom,
    }
    raw = json.dumps(webhook).encode()
    signature = "sha512=" + hmac.new(RENDER_SECRET.encode(), raw, hashlib.sha512).hexdigest()
    denied = await client.post(f"{API}/clips/lambda-webhook", content=raw)
    assert denied.status_code == 401

    done = await client.post(
        f"{API}/clips/lambda-webhook",
        content=raw,
        headers={"x-remotion-signature": signature, "content-type": "application/json"},
    )
    assert done.status_code == 200, done.text
    clips = await client.get(f"{API}/clips", headers=account.headers)
    assert clips.json()["items"][0]["status"] == "ready"
    assert clips.json()["items"][0]["download_available"] is True


@pytest.mark.asyncio
async def test_export_without_a_render_site_does_not_create_a_clip(
    client: httpx.AsyncClient, ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(release, "INGEST_KEYS_AVAILABLE", True)
    account, highlight_id = await _seed_highlight(client, ctx)
    ctx.settings.remotion_render_url = None
    ctx.settings.remotion_render_secret = None
    ctx.settings.remotion_function_name = None
    ctx.settings.remotion_serve_url = None
    response = await client.post(
        f"{API}/highlights/{highlight_id}/render",
        headers=account.headers,
        json={},
    )
    assert response.status_code == 503
    assert error_code(response) == "render_unconfigured"
    async with ctx.db.system_tx() as session:
        count = (
            await session.execute(
                select(Clip).where(Clip.organization_id == account.organization_id)
            )
        ).scalars().all()
    assert count == []
