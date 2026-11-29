"""On-box frames are taken at fixed times, and Luna receives that clock."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from app.services import ingest_onbox_analyze as onbox
from app.services.spike_signals import fuse_moments


def test_extract_frames_seeks_every_ten_seconds(monkeypatch, tmp_path: Path) -> None:
    video = tmp_path / "seg.mp4"
    video.write_bytes(b"x" * 20_000)
    out = tmp_path / "frames"
    seeks: list[str] = []

    def fake_run(cmd, **_kwargs):
        seeks.append(cmd[cmd.index("-ss") + 1])
        dest = Path(cmd[-1])
        seconds = float(seeks[-1])
        if seconds <= 20:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\xff\xd8" + bytes([int(seconds)]) + b"j" * 800)
        return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr="corrupt")

    monkeypatch.setattr(onbox, "_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(onbox.subprocess, "run", fake_run)

    frames = onbox.extract_frames(video, out)

    assert [time_ms for _path, time_ms in frames] == [0, 10_000, 20_000]
    assert frames[0][0].stat().st_size > 500
    assert "fps=" not in " ".join(str(part) for part in seeks)


def test_luna_timeline_keeps_word_and_frame_clocks(tmp_path: Path) -> None:
    frames = []
    for time_ms, marker in ((0, b"a"), (10_000, b"a"), (20_000, b"b")):
        path = tmp_path / f"t{time_ms}.jpg"
        path.write_bytes(b"\xff\xd8" + marker * 800)
        frames.append((path, time_ms))
    words = [
        {"text": "quiet", "start_ms": 170_000, "end_ms": 171_000},
        {"text": "gooooo", "start_ms": 180_000, "end_ms": 181_000},
    ]
    content = onbox._luna_content("quiet then gooooo", words, frames)
    timeline = json.loads(content[0]["text"])

    assert timeline["frames"] == [
        {"index": 1, "time_ms": 0},
        {"index": 2, "time_ms": 10_000},
        {"index": 3, "time_ms": 20_000},
    ]
    assert timeline["words"][1] == {"text": "gooooo", "start_ms": 180_000, "end_ms": 181_000}
    images = [block for block in content if "image" in block]
    assert len(images) == 2


def test_transcribe_reads_spot_word_times(monkeypatch) -> None:
    seen: dict[str, object] = {}

    class _Resp:
        def __init__(self, payload: dict) -> None:
            self._raw = json.dumps(payload).encode()

        def read(self) -> bytes:
            return self._raw

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

    def urlopen(req, timeout=0):  # noqa: ANN001
        _ = timeout
        url = req.full_url
        if url.endswith("/asr"):
            return _Resp({"url": "http://10.0.0.8:8081"})
        seen["audio"] = req.data
        seen["url"] = url
        return _Resp(
            {"text": "let's go", "words": [{"text": "go", "start_ms": 180000, "end_ms": 181000}]}
        )

    monkeypatch.setenv("ASR_PROVIDER", "whisper")
    monkeypatch.setenv("EVENT_URL", "https://streamclip.fr/api/v1/ingest/hooks/event")
    monkeypatch.setenv("HOOK", "hook-test")
    monkeypatch.setattr(onbox.urllib.request, "urlopen", urlopen)

    text, words = onbox.transcribe(b"RIFFwav", "tmp/lives/session/seg_0001.mp4")

    assert seen["url"] == "http://10.0.0.8:8081/transcribe"
    assert seen["audio"] == b"RIFFwav"
    assert text == "let's go"
    assert words == [{"text": "go", "start_ms": 180_000, "end_ms": 181_000}]


def test_analyze_posts_frames_to_luna(monkeypatch, tmp_path: Path) -> None:
    video = tmp_path / "seg.mp4"
    video.write_bytes(b"x" * 20_000)
    seen: dict[str, object] = {}

    def fake_frames(_video, out_dir: Path):
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "frame_0001.jpg"
        path.write_bytes(b"\xff\xd8" + b"j" * 800)
        return [(path, 0)]

    def fake_luna(**kwargs):
        seen["frames"] = list(kwargs["frames"])
        seen["transcript"] = kwargs["transcript_text"]
        return (
            [],
            "us.openai.gpt-6-luna",
            {"frames": 1, "empty_reason": "model_returned_no_moments"},
        )

    monkeypatch.setattr(onbox, "extract_frames", fake_frames)
    monkeypatch.setattr(onbox, "extract_audio_wav", lambda *_a, **_k: False)
    monkeypatch.setattr(onbox, "luna_analyze", fake_luna)
    monkeypatch.setattr(
        onbox,
        "post_analysis_result",
        lambda payload: seen.update(posted=payload) or True,
    )

    payload = onbox.analyze_segment_file(
        video_path=video,
        stream_session_id="session",
        sequence=1,
        storage_key="tmp/lives/session/seg_0001.mp4",
    )

    assert len(seen["frames"]) == 1
    assert payload["frames"] == 1
    assert payload["provider"] == "bedrock"
    assert payload["posted"] is True


def test_transcribe_skips_when_provider_is_none(monkeypatch) -> None:
    monkeypatch.setenv("ASR_PROVIDER", "none")
    assert onbox.transcribe(b"abc") == ("", [])


def _wav(seconds: int, loud_at: float) -> bytes:
    import io
    import math
    import struct
    import wave

    rate = 16000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for index in range(seconds * rate):
            at = index / rate
            amp = 8000 if loud_at <= at < loud_at + 3 else 180
            sample = int(amp * math.sin(2 * math.pi * 220 * at))
            frames += struct.pack("<h", sample)
        handle.writeframes(frames)
    return buf.getvalue()


def test_audio_spike_marks_the_loud_stretch() -> None:
    hits = onbox.audio_spike_times(_wav(90, 70))
    assert hits
    assert any(68_000 <= hit <= 76_000 for hit in hits)


def test_chat_spike_marks_a_burst() -> None:
    stamps = [second * 1000 for second in range(250)]
    stamps += [second * 1000 + offset for second in range(250, 260) for offset in range(0, 1000, 100)]
    hits = onbox.chat_spike_times(stamps, 300_000)
    assert hits
    assert any(250_000 <= hit <= 270_000 for hit in hits)


def test_quiet_video_without_chat_or_speech_still_becomes_a_clip() -> None:
    from app.services.spike_signals import keep_visible_video

    kept = keep_visible_video(
        [],
        frames=30,
        words=[],
        spikes=[],
        duration_ms=300_000,
    )
    assert len(kept) == 1
    assert kept[0]["title"] == "Extrait"
    assert kept[0]["end_ms"] == 60_000


def test_speech_without_a_moment_stays_empty() -> None:
    from app.services.spike_signals import keep_visible_video

    assert (
        keep_visible_video(
            [],
            frames=30,
            words=[{"text": "bonjour", "start_ms": 0, "end_ms": 400}],
            spikes=[],
            duration_ms=60_000,
        )
        == []
    )


def test_a_shout_without_a_transcript_is_still_a_moment() -> None:
    kept = fuse_moments(
        [],
        [{"kind": "audio", "time_ms": 40_000}],
        [],
        120_000,
    )
    assert len(kept) == 1
    assert kept[0]["title"] == "Cri"
    assert kept[0]["triggers"] == ["audio"]
    assert kept[0]["start_ms"] <= 40_000 <= kept[0]["end_ms"]


def test_fuse_keeps_a_shout_and_a_chat_burst() -> None:
    words = [
        {"text": "let's", "start_ms": 120_000, "end_ms": 120_400},
        {"text": "go", "start_ms": 120_400, "end_ms": 120_800},
    ]
    kept = fuse_moments(
        [],
        [{"kind": "audio", "time_ms": 10_000}, {"kind": "chat", "time_ms": 120_000}],
        words,
        180_000,
    )
    assert [item["triggers"] for item in kept] == [["audio"], ["chat"]]
    assert kept[0]["title"] == "Cri"
    assert kept[1]["title"] == "let's go"
    assert kept[1]["words"] == words


def test_chat_without_a_transcript_is_still_a_moment() -> None:
    kept = fuse_moments(
        [],
        [{"kind": "chat", "time_ms": 90_000}],
        [],
        180_000,
    )
    assert len(kept) == 1
    assert kept[0]["title"] == "Chat"
    assert kept[0]["words"] == []


def test_fuse_boosts_a_luna_moment_instead_of_duplicating_it() -> None:
    moment = {
        "start_ms": 90_000,
        "end_ms": 150_000,
        "score": 0.4,
        "title": "Déjà trouvé",
        "description": "",
        "hashtags": [],
        "category": "punchline",
        "words": [],
        "camera": {"detected": False, "x": 960, "y": 200},
    }
    kept = fuse_moments(
        [moment],
        [{"kind": "audio", "time_ms": 120_000}, {"kind": "chat", "time_ms": 121_000}],
        [{"text": "go", "start_ms": 120_000, "end_ms": 120_200}],
        180_000,
    )
    assert len(kept) == 1
    assert kept[0]["title"] == "Déjà trouvé"
    assert kept[0]["triggers"] == ["audio", "chat"]
    assert kept[0]["score"] > 0.4
