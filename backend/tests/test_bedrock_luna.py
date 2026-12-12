"""Unit tests for Luna moment clamping / non-overlap (no Bedrock call)."""

from __future__ import annotations

from app.services.bedrock_luna import (
    CameraBox,
    ViralMoment,
    _clamp_moment,
    _dedupe_non_overlapping,
    is_chain_moment,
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


def test_payoff_is_placed_five_to_fifteen_seconds_in() -> None:
    # The model started the clip on the 2–3s payoff.
    start, end = place_payoff_window(40_000, 100_000, None)
    assert start == 32_000
    assert end - start == 60_000
    assert 5_000 <= (40_000 - start) <= 15_000
    # Already has 8s of setup: leave it.
    assert place_payoff_window(20_000, 80_000, 28_000) == (20_000, 80_000)
    # Nothing exists before the segment.
    assert place_payoff_window(0, 60_000, None) == (0, 60_000)


def test_a_long_action_and_the_reaction_after_stay_in_the_minute() -> None:
    # Payoff at 40s: the action before it and the reaction after it both fit.
    assert place_payoff_window(0, 60_000, 40_000) == (0, 60_000)
    assert place_payoff_window(80_000, 140_000, 120_000) == (80_000, 140_000)
    # Peak past the returned minute: keep the action in front and a tail after.
    start, end = place_payoff_window(0, 60_000, 90_000)
    assert end - start == 60_000
    assert start < 90_000 < end
    assert 90_000 - start > 15_000
    assert end - 90_000 >= 8_000


def test_a_ko_chain_opens_on_the_first_kill_not_the_banner() -> None:
    # Luna clipped the score banner. The 5th KO is all that was in frame.
    title = "Enchaînement de 5 KO !"
    description = "Une action spectaculaire qui se termine par un enchaînement de cinq KO."
    assert is_chain_moment(title, description)
    assert not is_chain_moment("Beau KO", "Un seul élimination.")
    start, end = place_payoff_window(
        180_000, 240_000, 180_000, chain=True
    )
    assert end - start == 60_000
    assert start == 128_000
    assert start < 180_000 < end
    assert 180_000 - start > 45_000
    moment = _clamp_moment(
        {
            "start_ms": 180_000,
            "end_ms": 240_000,
            "peak_ms": 180_000,
            "score": 1,
            "payoff": "outcome",
            "title": title,
            "description": description,
        }
    )
    assert moment is not None
    assert moment.start_ms == 128_000
    assert moment.end_ms - moment.start_ms == 60_000
    # The model already opened on the first KO: keep that earlier start.
    assert place_payoff_window(100_000, 160_000, 155_000, chain=True) == (100_000, 160_000)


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
