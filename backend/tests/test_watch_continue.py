"""Watch lives stay on air for the whole broadcast, not one probe or one stall."""

from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text

from app.context import AppContext
from app.core import release
from app.services import twitch_channel, watch_poll
from tests.helpers import API, register

HOOK_SECRET = "ingest-hook-test-secret-value-32b"


@pytest.fixture(autouse=True)
def _configure(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(release, "INGEST_KEYS_AVAILABLE", True)
    monkeypatch.setattr(twitch_channel, "probe", lambda _login: ("", ""))
    ctx.settings.ingest_hook_secret = SecretStr(HOOK_SECRET)
    ctx.settings.ingest_public_host = "edge.ingest.test"
    yield
    ctx.settings.ingest_hook_secret = None
    ctx.settings.ingest_public_host = None


async def _save_watch(client: httpx.AsyncClient, headers: dict[str, str], channel: str) -> None:
    saved = await client.put(
        f"{API}/ingest/source",
        json={"slots": [{"mode": "watch", "platform": "twitch", "channel": channel}]},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text


async def _publish(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    issued = (await client.post(f"{API}/ingest/key", json={}, headers=headers)).json()
    public_id, _, secret = issued["stream_key"].partition("/")
    hook = {"x-streamclip-ingest-secret": HOOK_SECRET}
    auth = await client.post(
        f"{API}/ingest/hooks/auth",
        json={
            "action": "publish",
            "path": f"live/{public_id}",
            "protocol": "rtmp",
            "password": secret,
        },
        headers=hook,
    )
    assert auth.status_code == 200, auth.text
    return public_id


async def test_one_offline_probe_does_not_end_the_live(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(watch_poll, "is_live", lambda **_kwargs: True)
    account = await register(client, email="watch-blip@example.com")
    await _save_watch(client, account.headers, "kameto")
    await _publish(client, account.headers)

    monkeypatch.setattr(watch_poll, "is_live", lambda **_kwargs: False)
    first = await client.post(f"{API}/ingest/watch-sync", headers=account.headers)
    assert first.status_code == 200, first.text
    assert first.json()["live"] is True
    sessions = (await client.get(f"{API}/ingest/sessions", headers=account.headers)).json()["items"]
    assert sessions[0]["status"] == "live"

    second = await client.post(f"{API}/ingest/watch-sync", headers=account.headers)
    assert second.status_code == 200, second.text
    assert second.json()["live"] is False
    sessions = (await client.get(f"{API}/ingest/sessions", headers=account.headers)).json()["items"]
    assert sessions[0]["status"] == "completed"
    assert sessions[0]["end_reason"] == "signal_lost"


async def test_live_probe_reopens_and_stale_closer_does_not_drop_it(
    client: httpx.AsyncClient, ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kameto still live: a closed session comes back, and silence does not flip to waiting."""
    monkeypatch.setattr(watch_poll, "is_live", lambda **_kwargs: False)
    account = await register(client, email="watch-reopen@example.com")
    await _save_watch(client, account.headers, "kameto")
    await _publish(client, account.headers)

    async with ctx.db.system_tx() as session:
        await session.execute(
            text(
                "UPDATE stream_sessions"
                " SET status = 'completed',"
                "     end_reason = 'signal_lost',"
                "     ended_at = now(),"
                "     error_code = 'reconnect_exhausted',"
                "     error_message = '6',"
                "     last_media_at = now() - interval '20 minutes'"
                " WHERE organization_id = :org"
            ),
            {"org": account.organization_id},
        )

    monkeypatch.setattr(watch_poll, "is_live", lambda **_kwargs: True)
    synced = await client.post(f"{API}/ingest/watch-sync", headers=account.headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["live"] is True
    assert synced.json()["status"] == "starting"

    sessions = (await client.get(f"{API}/ingest/sessions", headers=account.headers)).json()["items"]
    assert sessions[0]["status"] == "live"
    assert sessions[0]["end_reason"] is None
