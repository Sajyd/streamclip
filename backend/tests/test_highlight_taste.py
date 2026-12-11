"""Likes and dislikes change the next highlight pass, not the one already saved."""

from __future__ import annotations

from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr

from app.context import AppContext
from app.core import release
from app.services.bedrock_luna import CameraBox, ViralMoment
from app.services.highlight_taste import TasteSample, apply_taste, taste_brief
from tests.helpers import API, register
from tests.test_highlights import HOOK_SECRET, _seed_session


def _moment(title: str, category: str, *, score: float = 0.8) -> ViralMoment:
    return ViralMoment(
        start_ms=0,
        end_ms=60_000,
        score=score,
        title=title,
        description=title,
        hashtags=[],
        words=[],
        camera=CameraBox(False, 960, 200),
        category=category,
    )


def test_taste_brief_lists_likes_and_dislikes() -> None:
    text = taste_brief(
        [
            TasteSample("like", "victory", "Clutch ace"),
            TasteSample("dislike", "epic_fail", "Menu freeze"),
            TasteSample("like", "victory", "Clutch ace"),
        ]
    )
    assert "Aimés: victory «Clutch ace»" in text
    assert "Refusés: epic_fail «Menu freeze»" in text
    assert text.count("Clutch ace") == 1


def test_apply_taste_boosts_likes_and_drops_a_rejected_category() -> None:
    samples = [
        TasteSample("like", "victory", "Clutch ace"),
        TasteSample("dislike", "epic_fail", "Menu freeze"),
        TasteSample("dislike", "epic_fail", "Lobby stall"),
    ]
    kept = apply_taste(
        [
            _moment("Idle screen", "epic_fail"),
            _moment("Final boss", "victory"),
            _moment("Quiet talk", "debate", score=0.7),
        ],
        samples,
    )
    by_title = {item.title: item for item in kept}
    assert "Idle screen" not in by_title
    assert by_title["Final boss"].score == pytest.approx(0.86)
    assert by_title["Final boss"].taste_delta == pytest.approx(0.06)
    assert by_title["Quiet talk"].score == pytest.approx(0.7)
    assert by_title["Quiet talk"].taste_delta == 0


def test_one_dislike_lowers_the_score_without_dropping_the_moment() -> None:
    kept = apply_taste(
        [_moment("Lobby stall", "epic_fail")],
        [TasteSample("dislike", "epic_fail", "Menu freeze")],
    )
    assert len(kept) == 1
    assert kept[0].score == pytest.approx(0.68)
    assert kept[0].taste_delta == pytest.approx(-0.12)


def _moment_payload(start_ms: int, title: str, category: str) -> dict:
    return {
        "start_ms": start_ms,
        "end_ms": start_ms + 60_000,
        "peak_ms": start_ms + 8_000,
        "score": 0.8,
        "payoff": "outcome",
        "title": title,
        "description": title,
        "hashtags": ["#live"],
        "category": category,
        "words": [{"text": "go", "start_ms": start_ms + 1_000, "end_ms": start_ms + 1_400}],
        "camera": {"detected": True, "x": 1600, "y": 220},
    }


async def _post_window(
    client: httpx.AsyncClient,
    *,
    stream_id: UUID,
    sequence: int,
    moments: list[dict],
    saved: int | None = None,
) -> None:
    posted = await client.post(
        f"{API}/ingest/hooks/segment-analysis",
        headers={"x-streamclip-ingest-secret": HOOK_SECRET},
        json={
            "stream_session_id": str(stream_id),
            "sequence": sequence,
            "storage_key": f"tmp/lives/{stream_id}/seg_{sequence:04d}.mp4",
            "size_bytes": 8_000_000,
            "frames": 60,
            "model": "global.openai.gpt-6-luna",
            "provider": "onbox",
            "transcript_text": "go",
            "transcript_words": [{"text": "go", "start_ms": 1_000, "end_ms": 1_400}],
            "moments": moments,
            "diagnostics": {"duration_ms": 300_000},
        },
    )
    assert posted.status_code == 200, posted.text
    assert posted.json()["moments"] == (len(moments) if saved is None else saved)


@pytest.mark.asyncio
async def test_reaction_shapes_the_next_analysis(
    client: httpx.AsyncClient, ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(release, "INGEST_KEYS_AVAILABLE", True)
    ctx.settings.ingest_hook_secret = SecretStr(HOOK_SECRET)
    account = await register(client, email="taste@example.com")
    other = await register(client, email="taste-other@example.com")
    stream = await _seed_session(ctx, account.organization_id)

    await _post_window(
        client,
        stream_id=stream.id,
        sequence=0,
        moments=[
            _moment_payload(10_000, "Clutch ace", "victory"),
            _moment_payload(80_000, "Menu freeze", "epic_fail"),
        ],
    )
    listed = await client.get(
        f"{API}/highlights",
        params={"stream_session_id": str(stream.id)},
        headers=account.headers,
    )
    assert listed.status_code == 200
    first = {item["title"]: item for item in listed.json()["items"]}
    assert first["Clutch ace"]["reaction"] is None
    assert first["Menu freeze"]["score"] == pytest.approx(0.8)

    liked = await client.post(
        f"{API}/highlights/{first['Clutch ace']['id']}/reaction",
        headers=account.headers,
        json={"reaction": "like"},
    )
    assert liked.status_code == 200, liked.text
    assert liked.json()["reaction"] == "like"
    disliked = await client.post(
        f"{API}/highlights/{first['Menu freeze']['id']}/reaction",
        headers=account.headers,
        json={"reaction": "dislike"},
    )
    assert disliked.status_code == 200
    assert disliked.json()["reaction"] == "dislike"

    stolen = await client.post(
        f"{API}/highlights/{first['Clutch ace']['id']}/reaction",
        headers=other.headers,
        json={"reaction": "dislike"},
    )
    assert stolen.status_code == 404

    await _post_window(
        client,
        stream_id=stream.id,
        sequence=1,
        moments=[
            _moment_payload(10_000, "Final boss", "victory"),
            _moment_payload(80_000, "Lobby stall", "epic_fail"),
        ],
    )
    mid = await client.get(
        f"{API}/highlights",
        params={"stream_session_id": str(stream.id)},
        headers=account.headers,
    )
    second = {item["title"]: item for item in mid.json()["items"]}
    assert second["Final boss"]["score"] == pytest.approx(0.86)
    assert second["Lobby stall"]["score"] == pytest.approx(0.68)
    # The vote does not rewrite the highlight that was already saved.
    assert second["Clutch ace"]["score"] == pytest.approx(0.8)
    assert second["Clutch ace"]["reaction"] == "like"

    again = await client.post(
        f"{API}/highlights/{second['Lobby stall']['id']}/reaction",
        headers=account.headers,
        json={"reaction": "dislike"},
    )
    assert again.status_code == 200

    await _post_window(
        client,
        stream_id=stream.id,
        sequence=2,
        moments=[
            _moment_payload(10_000, "Last round", "victory"),
            _moment_payload(80_000, "Idle screen", "epic_fail"),
        ],
        saved=1,
    )
    # The rejected category is not saved, so the hook reports one moment.
    # Re-query: Idle screen must be absent and the liked category still lands.
    final = await client.get(
        f"{API}/highlights",
        params={"stream_session_id": str(stream.id)},
        headers=account.headers,
    )
    titles = {item["title"] for item in final.json()["items"]}
    assert "Idle screen" not in titles
    assert "Last round" in titles

    cleared = await client.post(
        f"{API}/highlights/{first['Clutch ace']['id']}/reaction",
        headers=account.headers,
        json={"reaction": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["reaction"] is None
    detail = await client.get(
        f"{API}/highlights/{first['Clutch ace']['id']}",
        headers=account.headers,
    )
    assert detail.status_code == 200
    assert detail.json()["reaction"] is None
