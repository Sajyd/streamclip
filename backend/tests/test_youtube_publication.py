"""YouTube offline authorization, resumable transfer and public visibility."""

import json
from collections.abc import Callable
from functools import partial
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.models.enums import SocialPlatform
from app.services import social, social_upload

CALLBACK = "https://app.example/api/v1/social/oauth/callback"
UPLOAD_URL = "https://www.googleapis.com/upload/session"
PUBLIC = {"uploadStatus": "processed", "privacyStatus": "public"}


def _settings() -> Settings:
    return Settings(
        database_url=SecretStr("postgresql://example.test/local"),
        jwt_signing_keys=SecretStr("test:" + "x" * 40),
        public_app_url="https://app.example",
        social_google_client_id=" youtube-client\n",
        social_google_client_secret=SecretStr(" youtube-secret\n"),
        google_oauth_client_id="sign-in-client",
        google_oauth_client_secret=SecretStr("sign-in-secret"),
    )


def _mock(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    client = partial(httpx.AsyncClient, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(social_upload.httpx, "AsyncClient", client)


async def _upload() -> social_upload.UploadResult:
    return await social_upload.upload_clip(
        _settings(),
        platform=SocialPlatform.YOUTUBE,
        access_token="access",
        refresh_token=None,
        external_account_id="yt-1",
        title="Test",
        description="",
        video_bytes=b"video",
    )


async def test_offline_access_uses_the_same_credentials_on_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()
    url = social.build_authorize_url(settings, SocialPlatform.YOUTUBE, "state")
    params = parse_qs(urlsplit(url).query)
    assert params["access_type"] == ["offline"]
    assert params["prompt"] == ["consent"]
    assert params["client_id"] == ["youtube-client"]
    assert params["redirect_uri"] == [CALLBACK]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/channels"):
            assert request.headers["authorization"] == "Bearer first"
            assert request.url.params["mine"] == "true"
            return httpx.Response(200, json={"items": [{"id": "yt-1", "snippet": {"title": "A"}}]})
        assert request.url == social_upload.YOUTUBE_TOKEN
        form = parse_qs(request.content.decode())
        assert form["client_id"] == ["youtube-client"]
        assert form["client_secret"] == ["youtube-secret"]
        if form["grant_type"] == ["refresh_token"]:
            assert form["refresh_token"] == ["offline"]
            return httpx.Response(200, json={"access_token": "second"})
        assert form["redirect_uri"] == [CALLBACK]
        return httpx.Response(
            200,
            json={"access_token": "first", "refresh_token": "offline", "scope": params["scope"][0]},
        )

    _mock(monkeypatch, handler)
    result = await social_upload.exchange_youtube_code(
        settings, code="grant", redirect_uri=CALLBACK
    )
    assert result.external_account_id == "yt-1"
    assert result.display_name == "A"
    assert result.refresh_token == "offline"
    access, rotated, _expiry = await social_upload.refresh_youtube_token(
        settings, refresh_token=result.refresh_token
    )
    assert access == "second"
    assert rotated is None


@pytest.mark.parametrize(
    ("token", "hint"),
    [
        ({"access_token": "a"}, "hors connexion"),
        (
            {
                "access_token": "a",
                "refresh_token": "r",
                "scope": social_upload.YOUTUBE_PERMISSIONS[1],
            },
            "publication et la lecture",
        ),
        ({"access_token": "a", "refresh_token": "r"}, "Aucune chaîne"),
    ],
)
async def test_incomplete_google_grant_does_not_create_a_connected_account(
    monkeypatch: pytest.MonkeyPatch, token: dict[str, str], hint: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == social_upload.YOUTUBE_TOKEN:
            return httpx.Response(200, json=token)
        assert request.url.path.endswith("/channels")
        return httpx.Response(200, json={"items": []})

    _mock(monkeypatch, handler)
    with pytest.raises(social_upload.UploadManualRequired, match=hint):
        await social_upload.exchange_youtube_code(_settings(), code="grant", redirect_uri=CALLBACK)


@pytest.mark.parametrize(
    ("status", "error", "failure", "hint"),
    [
        (401, "invalid_client", social_upload.UploadManualRequired, "administrateur"),
        (400, "invalid_grant", social_upload.UploadManualRequired, "Reconnectez"),
        (503, "server_error", social_upload.UploadTransientError, "temporairement"),
        (429, "rate_limit", social_upload.UploadTransientError, "temporairement"),
    ],
)
async def test_refresh_errors_identify_who_can_fix_the_problem(
    monkeypatch: pytest.MonkeyPatch, status: int, error: str, failure: type[Exception], hint: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == social_upload.YOUTUBE_TOKEN
        return httpx.Response(status, json={"error": error, "error_description": "private data"})

    _mock(monkeypatch, handler)
    with pytest.raises(failure, match=hint) as exc:
        await social_upload.refresh_youtube_token(_settings(), refresh_token="old")
    assert "private data" not in str(exc.value)


async def test_refused_public_upload_never_silently_becomes_private(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["status"]["privacyStatus"] == "public"
        return httpx.Response(
            403, json={"error": {"errors": [{"reason": "forbiddenPrivacySetting"}]}}
        )

    _mock(monkeypatch, handler)
    with pytest.raises(social_upload.UploadManualRequired, match="forbiddenPrivacySetting"):
        await _upload()


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ({}, "PROCESSING"),
        ({"uploadStatus": "uploaded", "privacyStatus": "public"}, "PROCESSING"),
        ({"uploadStatus": "processed", "privacyStatus": "private"}, "MANUAL_REQUIRED"),
        ({"uploadStatus": "processed", "privacyStatus": "unlisted"}, "MANUAL_REQUIRED"),
        ({"uploadStatus": "failed", "failureReason": "codec"}, "FAILED"),
        ({"uploadStatus": "rejected", "rejectionReason": "duplicate"}, "FAILED"),
        (PUBLIC, "PUBLISH_COMPLETE"),
    ],
)
async def test_publication_requires_processing_and_public_visibility(
    monkeypatch: pytest.MonkeyPatch, status: dict[str, str], expected: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer access"
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": UPLOAD_URL})
        video = {"id": "vid-1", "status": status}
        if request.method == "PUT":
            assert request.url == UPLOAD_URL
            return httpx.Response(201, json=video)
        assert request.url.path == "/youtube/v3/videos"
        assert request.url.params["part"] == "status"
        assert request.url.params["id"] == "vid-1"
        return httpx.Response(200, json={"items": [video] if status else []})

    _mock(monkeypatch, handler)
    result = await _upload()
    assert result.external_post_id == "vid-1"
    assert result.pending == (expected != "PUBLISH_COMPLETE")
    state, video_id, reason = await social_upload.fetch_youtube_status("access", "vid-1")
    assert state == expected
    assert video_id == "vid-1"
    assert bool(reason) == (state in {"MANUAL_REQUIRED", "FAILED"})


@pytest.mark.parametrize("outcome", ["accepted", "interrupted", "unknown"])
async def test_lost_put_response_queries_original_upload_session(
    monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            assert not sent
            return httpx.Response(200, headers={"Location": UPLOAD_URL})
        assert request.url == UPLOAD_URL
        sent.append(request.content)
        if len(sent) == 1:
            raise httpx.ReadTimeout("No reply")
        if len(sent) == 2:
            assert request.headers["Content-Range"] == "bytes */5"
            if outcome == "unknown":
                return httpx.Response(503)
            if outcome == "interrupted":
                return httpx.Response(308, headers={"Range": "bytes=0-1"})
        else:
            assert request.headers["Content-Range"] == "bytes 2-4/5"
        return httpx.Response(201, json={"id": "vid-1", "status": PUBLIC})

    _mock(monkeypatch, handler)
    if outcome == "unknown":
        with pytest.raises(social_upload.UploadManualRequired, match="doublon"):
            await _upload()
    else:
        assert (await _upload()).external_post_id == "vid-1"
    assert sent == ([b"video", b"", b"deo"] if outcome == "interrupted" else [b"video", b""])
