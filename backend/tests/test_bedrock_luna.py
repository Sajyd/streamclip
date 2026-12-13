"""Unit tests for Luna moment clamping / non-overlap (no Bedrock call)."""

from __future__ import annotations

from app.services.bedrock_luna import (
    CameraBox,
    ViralMoment,
    _clamp_moment,
    _dedupe_non_overlapping,
    moments_to_json,
    place_payoff_window,
)


def test_clamp_prefers_sixty_seconds() -> None:
    moment = _clamp_moment(
        {
            "start_ms": 10_000,
            "end_ms": 45_000,  # 35s → stretch toward 60
            "score": 0.9,
            "payoff": "outcome",
            "title": "Boom",
            "description": "desc #viral",
            "hashtags": ["#viral"],
            "words": [{"text": "hi", "start_ms": 10_000, "end_ms": 10_200}],
            "camera": {"detected": True, "x": 1600, "y": 180},
            "category": "punchline",
        }
    )
    assert moment is not None
    assert moment.end_ms - moment.start_ms == 60_000
    assert moment.camera.detected is True
    assert moment.camera.x == 1600


def test_the_highlighted_moment_sits_around_thirty_seconds() -> None:
    # The model opened the clip on the moment.
    start, end = place_payoff_window(40_000, 100_000, None)
    assert (start, end) == (10_000, 70_000)
    assert 40_000 - start == 30_000
    # A peak already in hand is moved to the middle, whatever the moment is.
    assert place_payoff_window(20_000, 80_000, 28_000) == (0, 60_000)
    assert place_payoff_window(80_000, 140_000, 120_000) == (90_000, 150_000)
    assert place_payoff_window(0, 60_000, 90_000) == (60_000, 120_000)
    # Nothing exists before the segment, or after it.
    assert place_payoff_window(0, 60_000, None) == (0, 60_000)
    assert place_payoff_window(280_000, 300_000, 290_000, segment_ms=300_000) == (
        240_000,
        300_000,
    )


def test_a_perfect_score_without_a_payoff_is_capped() -> None:
    capped = _clamp_moment(
        {
            "start_ms": 0,
            "end_ms": 60_000,
            "score": 1,
            "title": "Fight",
            "description": "lots of action",
        }
    )
    assert capped is not None
    assert capped.score == 0.6
    assert (
        _clamp_moment(
            {
                "start_ms": 0,
                "end_ms": 60_000,
                "score": 1,
                "payoff": "none",
                "title": "Farm",
            }
        )
        is None
    )
    kept = _clamp_moment(
        {
            "start_ms": 0,
            "end_ms": 60_000,
            "score": 0.95,
            "payoff": "reveal",
            "title": "Clutch",
        }
    )
    assert kept is not None
    assert kept.score == 0.95


def test_a_sleeping_streamer_is_not_a_highlight() -> None:
    # Game payoff behind a sleeping facecam used to come back as score 1.
    dropped = _clamp_moment(
        {
            "start_ms": 0,
            "end_ms": 60_000,
            "score": 1,
            "payoff": "outcome",
            "presence": "asleep",
            "title": "Victoire écrasante",
            "description": "Le jeu se termine pendant que le streamer dort",
        }
    )
    assert dropped is None
    assert (
        _clamp_moment(
            {
                "start_ms": 0,
                "end_ms": 60_000,
                "score": 1,
                "payoff": "asleep",
                "presence": "awake",
                "title": "Farm",
            }
        )
        is None
    )
    awake = _clamp_moment(
        {
            "start_ms": 0,
            "end_ms": 60_000,
            "score": 0.9,
            "payoff": "outcome",
            "presence": "awake",
            "title": "Clutch",
        }
    )
    assert awake is not None
    assert awake.score == 0.9


def test_dedupe_keeps_higher_score() -> None:
    cam = CameraBox(False, 960, 200)
    a = ViralMoment(
        start_ms=0,
        end_ms=60_000,
        score=0.5,
        title="a",
        description="",
        hashtags=[],
        words=[],
        camera=cam,
    )
    b = ViralMoment(
        start_ms=30_000,
        end_ms=90_000,
        score=0.9,
        title="b",
        description="",
        hashtags=[],
        words=[],
        camera=cam,
    )
    kept = _dedupe_non_overlapping([a, b])
    assert len(kept) == 1
    assert kept[0].title == "b"


def test_moments_to_json_shape() -> None:
    payload = moments_to_json(
        [
            ViralMoment(
                start_ms=0,
                end_ms=60_000,
                score=0.8,
                title="T",
                description="D #x",
                hashtags=["#x"],
                words=[{"text": "ok", "start_ms": 0, "end_ms": 100}],
                camera=CameraBox(True, 100, 200),
            )
        ]
    )
    assert payload[0]["camera"]["x"] == 100
    assert payload[0]["words"][0]["text"] == "ok"
