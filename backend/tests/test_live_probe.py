"""Platform live probes must not need EC2 or Streamlink."""

from app.services import live_probe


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
