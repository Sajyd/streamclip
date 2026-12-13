"""On-box frames are taken at fixed times, and Luna receives that clock."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from app.services import ingest_onbox_analyze as onbox
from app.services.spike_signals import enrich_moments, fuse_moments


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
    labels = [block["text"] for block in content if "text" in block and block["text"].startswith("frame at")]
    assert labels == [
        "frame at 0 ms",
        "frame at 10000 ms same",
        "frame at 20000 ms",
    ]


def test_transcribe_reads_spot_word_times(monkeypatch) -> None:
    seen: dict[str, object] = {}

    class _Resp:
        status = 200

        def __init__(self, payload: dict) -> None:
            self._raw = json.dumps(payload).encode()

        def read(self) -> bytes:
            return self._raw

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

    def urlopen(req, timeout=0):
        _ = timeout
        url = req.full_url
        if url.endswith("/asr"):
            return _Resp({"url": "http://10.0.0.8:8081"})
        if url.endswith("/health"):
            return _Resp({"ok": True})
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


def test_transcribe_asks_to_start_at_most_twice_without_s3(monkeypatch) -> None:
    calls = {"asr": 0}

    class _Resp:
        status = 200

        def __init__(self, payload: dict) -> None:
            self._raw = json.dumps(payload).encode()

        def read(self) -> bytes:
            return self._raw

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

    def urlopen(req, timeout=0):
        _ = timeout
        assert req.full_url.endswith("/asr")
        calls["asr"] += 1
        return _Resp({"url": "", "error": "retry_wait:InsufficientInstanceCapacity"})

    monkeypatch.setenv("ASR_PROVIDER", "whisper")
    monkeypatch.delenv("S3_BUCKET", raising=False)
    monkeypatch.setenv("EVENT_URL", "https://streamclip.fr/api/v1/ingest/hooks/event")
    monkeypatch.setenv("HOOK", "hook-test")
    monkeypatch.setattr(onbox.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(onbox.urllib.request, "urlopen", urlopen)

    assert onbox.transcribe(b"RIFFwav") == ("", [])
    assert calls["asr"] == onbox._SPOT_LOOKUP_ATTEMPTS
    assert onbox._ASR_ERROR == "retry_wait:InsufficientInstanceCapacity"


def test_transcribe_falls_back_to_aws_when_spot_is_cold(monkeypatch) -> None:
    seen: dict[str, object] = {"asr_lookups": 0}

    class _Resp:
        status = 200

        def __init__(self, payload: dict) -> None:
            self._raw = json.dumps(payload).encode()

        def read(self) -> bytes:
            return self._raw

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

    def urlopen(req, timeout=0):
        _ = timeout
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/asr"):
            seen["asr_lookups"] = int(seen["asr_lookups"]) + 1
            return _Resp({"url": "", "error": "retry_wait:InsufficientInstanceCapacity"})
        seen["transcript_url"] = url
        return _Resp(
            {
                "results": {
                    "transcripts": [{"transcript": "let's go"}],
                    "items": [
                        {
                            "type": "pronunciation",
                            "start_time": "180.0",
                            "end_time": "181.0",
                            "alternatives": [{"content": "go"}],
                        }
                    ],
                }
            }
        )

    class _Transcribe:
        def start_transcription_job(self, **kwargs):
            seen["start"] = kwargs
            return {}

        def get_transcription_job(self, **_kwargs):
            return {
                "TranscriptionJob": {
                    "TranscriptionJobStatus": "COMPLETED",
                    "Transcript": {"TranscriptFileUri": "https://example.com/transcript.json"},
                }
            }

        def delete_transcription_job(self, **_kwargs):
            seen["deleted"] = True

    class _Boto3:
        def client(self, name, region_name=None):
            seen["client"] = name
            seen["region"] = region_name
            return _Transcribe()

    monkeypatch.setenv("ASR_PROVIDER", "whisper")
    monkeypatch.setenv("S3_BUCKET", "stream-clip")
    monkeypatch.setenv("AWS_REGION", "eu-north-1")
    monkeypatch.setenv("EVENT_URL", "https://streamclip.fr/api/v1/ingest/hooks/event")
    monkeypatch.setenv("HOOK", "hook-test")
    monkeypatch.setattr(onbox.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(onbox.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(onbox, "_boto3", lambda: _Boto3())

    text, words = onbox.transcribe(b"RIFFwav", "tmp/lives/session/seg_0001.mp4")

    assert seen["asr_lookups"] == 1
    assert seen["client"] == "transcribe"
    assert seen["start"]["Media"]["MediaFileUri"] == (
        "s3://stream-clip/tmp/lives/session/seg_0001.mp4"
    )
    assert seen["deleted"] is True
    assert text == "let's go"
    assert words == [{"text": "go", "start_ms": 180_000, "end_ms": 181_000}]
    assert onbox._ASR_ERROR == ""


def test_transcribe_falls_back_when_whisper_is_unhealthy(monkeypatch) -> None:
    seen: dict[str, object] = {}

    class _Resp:
        status = 200

        def __init__(self, payload: dict) -> None:
            self._raw = json.dumps(payload).encode()

        def read(self) -> bytes:
            return self._raw

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

    def urlopen(req, timeout=0):
        _ = timeout
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/asr"):
            return _Resp({"url": "http://10.0.0.8:8081"})
        if url.endswith("/health"):
            raise OSError("connection refused")
        seen["transcript_url"] = url
        return _Resp(
            {
                "results": {
                    "transcripts": [{"transcript": "c'est trop cher"}],
                    "items": [
                        {
                            "type": "pronunciation",
                            "start_time": "12.0",
                            "end_time": "12.4",
                            "alternatives": [{"content": "cher"}],
                        }
                    ],
                }
            }
        )

    class _Transcribe:
        def start_transcription_job(self, **kwargs):
            seen["start"] = kwargs
            return {}

        def get_transcription_job(self, **_kwargs):
            return {
                "TranscriptionJob": {
                    "TranscriptionJobStatus": "COMPLETED",
                    "Transcript": {"TranscriptFileUri": "https://example.com/transcript.json"},
                }
            }

        def delete_transcription_job(self, **_kwargs):
            seen["deleted"] = True

    class _Boto3:
        def client(self, name, region_name=None):
            seen["client"] = name
            return _Transcribe()

    monkeypatch.setenv("ASR_PROVIDER", "whisper")
    monkeypatch.setenv("S3_BUCKET", "stream-clip")
    monkeypatch.setenv("AWS_REGION", "eu-north-1")
    monkeypatch.setenv("EVENT_URL", "https://streamclip.fr/api/v1/ingest/hooks/event")
    monkeypatch.setenv("HOOK", "hook-test")
    monkeypatch.setattr(onbox.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(onbox.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(onbox, "_boto3", lambda: _Boto3())

    text, words = onbox.transcribe(b"RIFFwav", "tmp/lives/session/seg_0001.mp4")

    assert seen["client"] == "transcribe"
    assert seen["start"]["Media"]["MediaFileUri"].endswith("seg_0001.mp4")
    assert text == "c'est trop cher"
    assert words[0]["text"] == "cher"
    assert onbox._ASR_ERROR == ""


def test_extract_audio_forces_pcm_wav(monkeypatch, tmp_path: Path) -> None:
    video = tmp_path / "seg.mp4"
    video.write_bytes(b"x" * 2000)
    seen: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        seen.append(list(cmd))
        Path(cmd[-1]).write_bytes(b"RIFF" + b"\0" * 2000)
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(onbox, "_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(onbox.subprocess, "run", fake_run)

    assert onbox.extract_audio_wav(video, tmp_path / "audio.wav") is True
    cmd = seen[0]
    assert cmd[cmd.index("-c:a") + 1] == "pcm_s16le"
    assert cmd[cmd.index("-f") + 1] == "wav"
    assert cmd[cmd.index("-map") + 1] == "0:a:0"
    assert "-vn" in cmd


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
    stamps += [
        second * 1000 + offset for second in range(250, 260) for offset in range(0, 1000, 100)
    ]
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
    assert kept[0]["title"] == "Bruit fort détecté"
    assert kept[0]["triggers"] == ["audio"]
    assert kept[0]["start_ms"] <= 40_000 <= kept[0]["end_ms"]


def test_luna_timeline_passes_asr_words_without_spike_signals(tmp_path: Path) -> None:
    frame = tmp_path / "t000.jpg"
    frame.write_bytes(b"\xff\xd8" + b"x" * 800)
    words = [
        {"text": "let's", "start_ms": 15_000, "end_ms": 15_400},
        {"text": "go", "start_ms": 15_400, "end_ms": 15_800},
    ]
    timeline = json.loads(onbox._luna_timeline("let's go", words, [(frame, 0)]))
    assert "signals" not in timeline
    assert timeline["words"] == words


def test_sleeping_streamer_with_a_game_behind_is_dropped() -> None:
    assert (
        onbox._clamp_moment(
            {
                "start_ms": 0,
                "end_ms": 60_000,
                "score": 1,
                "payoff": "outcome",
                "presence": "asleep",
                "title": "Victoire écrasante de Kameto",
                "description": "Le jeu confirme le score",
            }
        )
        is None
    )

    class _Client:
        def converse(self, **_kwargs: object) -> dict:
            body = {
                "presence": "asleep",
                "camera": {"detected": True, "x": 400, "y": 900},
                "moments": [
                    {
                        "start_ms": 0,
                        "end_ms": 60_000,
                        "peak_ms": 30_000,
                        "score": 1,
                        "payoff": "outcome",
                        "presence": "awake",
                        "title": "Victoire",
                        "description": "Le jeu",
                    }
                ],
            }
            return {
                "output": {"message": {"content": [{"text": json.dumps(body)}]}},
                "stopReason": "end_turn",
                "usage": {},
            }

    moments, _model, diagnostics = onbox.luna_analyze(
        transcript_text="",
        transcript_words=[],
        frames=[],
        client=_Client(),
    )
    assert moments == []
    assert diagnostics["empty_reason"] == "streamer_asleep"


def test_clamp_moment_drops_luna_invented_words() -> None:
    moment = onbox._clamp_moment(
        {
            "start_ms": 10_000,
            "end_ms": 70_000,
            "score": 0.8,
            "title": "Titre",
            "description": "Desc",
            "hashtags": ["#live"],
            "category": "reaction",
            "words": [{"text": "inventé", "start_ms": 0, "end_ms": 10}],
            "camera": {"detected": False, "x": 960, "y": 200},
        }
    )
    assert moment is not None
    assert moment["words"] == []


def test_fuse_keeps_luna_title_when_spike_overlaps() -> None:
    moment = {
        "start_ms": 10_000,
        "end_ms": 70_000,
        "score": 0.7,
        "title": "Titre Luna",
        "description": "Desc Luna #live",
        "hashtags": ["#live"],
        "category": "punchline",
        "words": [],
        "camera": {"detected": False, "x": 960, "y": 200},
        "triggers": ["audio"],
    }
    kept = fuse_moments(
        [moment],
        [{"kind": "chat", "time_ms": 40_000}],
        [{"text": "gg", "start_ms": 30_000, "end_ms": 30_200}],
        120_000,
    )
    assert len(kept) == 1
    assert kept[0]["title"] == "Titre Luna"
    assert kept[0]["description"].startswith("Desc Luna")
    assert kept[0]["triggers"] == ["audio", "chat"]


def test_fuse_keeps_a_shout_but_not_a_chat_only_burst() -> None:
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
    # Chat-only spikes never invent clips (AFK / empty stream with hype chat).
    assert [item["triggers"] for item in kept] == [["audio"]]
    assert kept[0]["title"] == "Bruit fort détecté"


def test_chat_on_fire_without_visuals_is_not_a_moment() -> None:
    kept = fuse_moments(
        [],
        [{"kind": "chat", "time_ms": 90_000}],
        [],
        180_000,
    )
    assert kept == []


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


def test_enrich_fills_transcript_camera_and_hashtags_for_audio_moments() -> None:
    words = [
        {"text": "let's", "start_ms": 12_000, "end_ms": 12_400},
        {"text": "go", "start_ms": 12_400, "end_ms": 12_800},
        {"text": "oui", "start_ms": 90_000, "end_ms": 90_300},
    ]
    fused = fuse_moments(
        [
            {
                "start_ms": 80_000,
                "end_ms": 140_000,
                "score": 0.9,
                "title": "Luna",
                "description": "Trouvé #luna",
                "hashtags": ["#luna"],
                "category": "punchline",
                "words": [{"text": "wrong", "start_ms": 0, "end_ms": 10}],
                "camera": {"detected": True, "x": 1600, "y": 220},
            }
        ],
        [{"kind": "audio", "time_ms": 20_000}],
        words,
        180_000,
    )
    kept = enrich_moments(fused, words)
    audio = next(item for item in kept if item["triggers"] == ["audio"])
    luna = next(item for item in kept if item["title"] == "Luna")
    assert audio["words"] == words[:2]
    assert audio["camera"] == {"detected": True, "x": 1600, "y": 220}
    assert "#highlight" in audio["hashtags"]
    assert "#reaction" in audio["hashtags"]
    assert "#highlight" in audio["description"]
    assert luna["words"] == [words[2]]
    assert luna["camera"]["detected"] is True


def test_enrich_uses_segment_camera_when_moments_miss_it() -> None:
    moments = fuse_moments(
        [],
        [{"kind": "audio", "time_ms": 50_000}],
        [{"text": "gg", "start_ms": 40_000, "end_ms": 40_400}],
        120_000,
    )
    kept = enrich_moments(
        moments,
        [{"text": "gg", "start_ms": 40_000, "end_ms": 40_400}],
        camera={"detected": True, "x": 300, "y": 180},
    )
    assert kept[0]["camera"] == {"detected": True, "x": 300, "y": 180}
    assert kept[0]["words"][0]["text"] == "gg"


def test_hot_chat_still_boosts_an_existing_luna_moment() -> None:
    moment = {
        "start_ms": 60_000,
        "end_ms": 120_000,
        "score": 0.55,
        "title": "Clutch",
        "description": "Action #live",
        "hashtags": ["#live"],
        "category": "reaction",
        "words": [],
        "camera": {"detected": False, "x": 960, "y": 200},
    }
    kept = fuse_moments(
        [moment],
        [{"kind": "chat", "time_ms": 90_000}],
        [],
        180_000,
    )
    assert len(kept) == 1
    assert kept[0]["title"] == "Clutch"
    assert kept[0]["triggers"] == ["chat"]
    assert kept[0]["score"] > 0.55


def test_attach_words_uses_only_fastwhisper_timings() -> None:
    moments = [
        {
            "start_ms": 0,
            "end_ms": 30_000,
            "words": [{"text": "inventé", "start_ms": 0, "end_ms": 100}],
        },
        {
            "start_ms": 60_000,
            "end_ms": 90_000,
            "words": [{"text": "luna", "start_ms": 60_000, "end_ms": 60_100}],
        },
    ]
    asr = [
        {"text": "vrai", "start_ms": 1_000, "end_ms": 1_400},
        {"text": "mot", "start_ms": 1_400, "end_ms": 1_800},
    ]
    onbox._attach_words(moments, asr)
    assert moments[0]["words"] == asr
    # No ASR words in range → empty, never keep Luna-invented timings.
    assert moments[1]["words"] == []
