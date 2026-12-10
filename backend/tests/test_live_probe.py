"""Platform live probes must not need EC2 or Streamlink."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.models.enums import IngestNodeStatus
from app.services import live_probe, watch_poll


def test_twitch_live_true(monkeypatch) -> None:
    def fake_urlopen(request, timeout=8):  # noqa: ARG001
        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"data":{"user":{"stream":{"id":"1","type":"live"}}}}'

        return Resp()

    monkeypatch.setattr(live_probe.urllib.request, "urlopen", fake_urlopen)
    assert live_probe.is_live(platform="twitch", channel="xqc") is True


def test_twitch_live_false(monkeypatch) -> None:
    def fake_urlopen(request, timeout=8):  # noqa: ARG001
        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"data":{"user":{"stream":null}}}'

        return Resp()

    monkeypatch.setattr(live_probe.urllib.request, "urlopen", fake_urlopen)
    assert live_probe.is_live(platform="twitch", channel="xqc") is False


def test_kick_live_true(monkeypatch) -> None:
    def fake_urlopen(request, timeout=8):  # noqa: ARG001
        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"livestream":{"id":99,"is_live":true}}'

            def geturl(self):
                return "https://kick.com/api/v2/channels/x"

        return Resp()

    monkeypatch.setattr(live_probe.urllib.request, "urlopen", fake_urlopen)
    assert live_probe.is_live(platform="kick", channel="x") is True


def test_unknown_platform_returns_none() -> None:
    assert live_probe.is_live(platform="other", channel="x") is None


def test_fresh_spot_without_a_session_is_not_relaunched() -> None:
    now = datetime.now(UTC)
    node = SimpleNamespace(
        status=IngestNodeStatus.READY,
        launched_at=now - timedelta(minutes=2),
        created_at=now - timedelta(minutes=2),
        details={},
    )
    assert watch_poll._slot_needs_relaunch(node, None, now) is False


def test_quiet_spot_with_no_session_is_relaunched_after_the_stall() -> None:
    now = datetime.now(UTC)
    node = SimpleNamespace(
        status=IngestNodeStatus.READY,
        launched_at=now - timedelta(minutes=20),
        created_at=now - timedelta(minutes=20),
        details={},
    )
    assert watch_poll._slot_needs_relaunch(node, None, now) is True


def test_fresh_relaunch_stamp_blocks_another_replace() -> None:
    now = datetime.now(UTC)
    node = SimpleNamespace(
        status=IngestNodeStatus.READY,
        launched_at=now - timedelta(minutes=20),
        created_at=now - timedelta(minutes=20),
        details={"watch_source_relaunch": (now - timedelta(minutes=2)).isoformat()},
    )
    assert watch_poll._slot_needs_relaunch(node, None, now) is False
