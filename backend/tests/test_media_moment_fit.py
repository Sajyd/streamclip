"""Highlights require a full minute of playable media."""

from __future__ import annotations

from app.services.ingest import analysis_bill_ms, analysis_media_ms
from app.services.spike_signals import fit_moments_to_media, keep_visible_video


def test_short_file_keeps_reported_media_for_moments() -> None:
    media = analysis_media_ms(
        reported_ms=3_000, size_bytes=2_000_000, frames=1, window_ms=300_000
    )
    bill = analysis_bill_ms(
        reported_ms=3_000,
        size_bytes=2_000_000,
        frames=1,
        remaining_ms=300_000,
        window_ms=300_000,
    )
    assert media == 3_000
    assert bill == 300_000


def test_broken_probe_with_many_frames_inflates_media() -> None:
    assert (
        analysis_media_ms(
            reported_ms=1_000, size_bytes=8_000_000, frames=40, window_ms=300_000
        )
        == 300_000
    )


def test_fit_moments_drops_media_under_one_minute() -> None:
    assert (
        fit_moments_to_media(
            [{"start_ms": 0, "end_ms": 60_000, "score": 0.9, "title": "x"}],
            3_000,
        )
        == []
    )


def test_fit_moments_keeps_full_minute_inside_media() -> None:
    fitted = fit_moments_to_media(
        [{"start_ms": 0, "end_ms": 60_000, "score": 0.9, "title": "x"}],
        120_000,
    )
    assert fitted == [{"start_ms": 0, "end_ms": 60_000, "score": 0.9, "title": "x"}]


def test_fit_moments_drops_partial_minute_at_eof() -> None:
    assert (
        fit_moments_to_media(
            [{"start_ms": 90_000, "end_ms": 150_000, "score": 0.9}],
            120_000,
        )
        == []
    )


def test_quiet_video_under_one_minute_stays_empty() -> None:
    assert (
        keep_visible_video(
            [],
            frames=3,
            words=[],
            spikes=[],
            duration_ms=3_000,
        )
        == []
    )
