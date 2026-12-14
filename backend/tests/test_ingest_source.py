"""Streamlink (default) or RTMP: one live handle per simultaneous slot."""

import httpx
import pytest
from sqlalchemy import update

from app.models.billing import Plan
from app.services import twitch_channel
from tests.helpers import API, error_code, register


@pytest.fixture(autouse=True)
def _twitch_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(twitch_channel, "probe", lambda _login: ("", ""))


async def test_ingest_source_defaults_to_one_watch_slot(client: httpx.AsyncClient) -> None:
    account = await register(client)
    current = await client.get(f"{API}/ingest/source", headers=account.headers)
    assert current.status_code == 200, current.text
    assert current.json() == {
        "slot_count": 1,
        "max_slots": 1,
        "slots": [
            {
                "mode": "watch",
                "platform": "twitch",
                "channel": "",
                "stream_url": "",
                "channel_error": "",
                "chat_error": "",
                "auto_publish": [],
            }
        ],
    }


async def test_channel_is_required_and_checked(client: httpx.AsyncClient, monkeypatch) -> None:
    account = await register(client)
    empty = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={"slots": [{"mode": "watch", "platform": "twitch", "channel": ""}]},
    )
    assert empty.status_code == 400
    assert error_code(empty) == "channel_required"

    bad = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={"slots": [{"mode": "watch", "platform": "twitch", "channel": "no spaces"}]},
    )
    assert bad.status_code == 400
    assert error_code(bad) == "invalid_channel"

    monkeypatch.setattr(
        twitch_channel,
        "probe",
        lambda _login: ("Chaîne introuvable. Vérifiez le nom, sans le @.", ""),
    )
    missing = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={"slots": [{"mode": "watch", "platform": "twitch", "channel": "nobody"}]},
    )
    assert missing.status_code == 400
    assert error_code(missing) == "channel_not_found"
    assert "introuvable" in missing.json()["error"]["message"]


async def test_chat_problem_is_saved_and_shown(client: httpx.AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(
        twitch_channel,
        "probe",
        lambda _login: ("", "Chat injoignable. Vérifiez le nom, ou réessayez dans un instant."),
    )
    account = await register(client)
    saved = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={"slots": [{"mode": "watch", "platform": "twitch", "channel": "@XQC"}]},
    )
    assert saved.status_code == 200, saved.text
    slot = saved.json()["slots"][0]
    assert slot["channel"] == "xqc"
    assert slot["mode"] == "watch"
    assert slot["platform"] == "twitch"
    assert "twitch.tv/xqc" in slot["stream_url"]
    assert "Chat injoignable" in slot["chat_error"]


async def test_kick_and_youtube_urls_are_accepted(client: httpx.AsyncClient) -> None:
    account = await register(client)
    saved = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={
            "slots": [
                {
                    "mode": "watch",
                    "platform": "kick",
                    "channel": "https://kick.com/Nickmercs",
                }
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    slot = saved.json()["slots"][0]
    assert slot["platform"] == "kick"
    assert slot["channel"].lower() == "nickmercs"
    assert "kick.com/" in slot["stream_url"]


async def test_two_live_plan_stores_two_channels(
    client: httpx.AsyncClient, ctx
) -> None:
    async with ctx.db.system_tx() as session:
        await session.execute(
            update(Plan).where(Plan.code == "free").values(max_concurrent_streams=2)
        )
    try:
        await _two_slots(client)
    finally:
        async with ctx.db.system_tx() as session:
            await session.execute(
                update(Plan).where(Plan.code == "free").values(max_concurrent_streams=1)
            )


async def _two_slots(client: httpx.AsyncClient) -> None:
    account = await register(client)
    # Plan allows 2 — start with one live, then grow to two.
    one = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={"slots": [{"mode": "watch", "platform": "twitch", "channel": "onlyone"}]},
    )
    assert one.status_code == 200, one.text
    assert one.json()["slot_count"] == 1
    assert one.json()["max_slots"] == 2

    saved = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={
            "slots": [
                {"mode": "watch", "platform": "twitch", "channel": "foo_bar"},
                {"mode": "rtmp", "platform": "youtube", "channel": "@OtherChan"},
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["slot_count"] == 2
    assert body["max_slots"] == 2
    assert [slot["channel"] for slot in body["slots"]] == ["foo_bar", "OtherChan"]
    assert [slot["mode"] for slot in body["slots"]] == ["watch", "rtmp"]
    assert [slot["platform"] for slot in body["slots"]] == ["twitch", "youtube"]

    refused = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={
            "slots": [
                {"mode": "watch", "platform": "twitch", "channel": "a"},
                {"mode": "watch", "platform": "twitch", "channel": "b"},
                {"mode": "watch", "platform": "twitch", "channel": "c"},
            ]
        },
    )
    assert refused.status_code == 400
    assert error_code(refused) == "slot_count"


async def test_auto_publish_is_per_live(client: httpx.AsyncClient, monkeypatch) -> None:
    from app.services import entitlements

    async def _paid(_session, _organization_id):  # type: ignore[no-untyped-def]
        return False

    monkeypatch.setattr(entitlements, "watermark_required", _paid)
    account = await register(client)
    saved = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={"slots": [{"mode": "watch", "platform": "kick", "channel": "nickmercs"}]},
    )
    assert saved.status_code == 200, saved.text

    armed = await client.put(
        f"{API}/ingest/slots/0/auto-publish",
        headers=account.headers,
        json={"platforms": ["youtube", "instagram"]},
    )
    assert armed.status_code == 200, armed.text
    assert armed.json()["slots"][0]["auto_publish"] == ["youtube", "instagram"]

    # Saving the URL again must not clear the live's choice.
    again = await client.put(
        f"{API}/ingest/source",
        headers=account.headers,
        json={"slots": [{"mode": "watch", "platform": "kick", "channel": "https://kick.com/nickmercs"}]},
    )
    assert again.status_code == 200, again.text
    assert again.json()["slots"][0]["auto_publish"] == ["youtube", "instagram"]

    cleared = await client.put(
        f"{API}/ingest/slots/0/auto-publish",
        headers=account.headers,
        json={"platforms": []},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["slots"][0]["auto_publish"] == []
