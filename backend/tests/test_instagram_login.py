"""Instagram Login and Reels use the Instagram graph and an Instagram app pair."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.models.enums import SocialPlatform
from app.services import social, social_upload

CALLBACK = "https://app.example/api/v1/social/oauth/callback"


def _settings() -> Settings:
    return Settings(
        database_url=SecretStr("postgresql://example.test/local"),
        jwt_signing_keys=SecretStr("test:" + "x" * 40),
        public_app_url="https://app.example",
        social_oauth_redirect_url=CALLBACK,
        social_instagram_app_id="ig-app",
        social_instagram_app_secret=SecretStr("ig-secret"),
        social_meta_app_id="meta-app",
        social_meta_app_secret=SecretStr("meta-secret"),
    )


def _mock_instagram(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    client = partial(httpx.AsyncClient, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(social_upload.httpx, "AsyncClient", client)


def test_instagram_never_combines_different_app_credentials() -> None:
    settings = _settings()
    settings.social_instagram_app_secret = None
    assert social.credentials_for(settings, SocialPlatform.INSTAGRAM) is None
    settings.social_instagram_app_id = None
    assert social.credentials_for(settings, SocialPlatform.INSTAGRAM) == ("meta-app", "meta-secret")


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapped", [True, False])
async def test_instagram_login_uses_product_credentials_and_exact_callback(
    monkeypatch: pytest.MonkeyPatch, *, wrapped: bool
) -> None:
    settings = _settings()
    login = social.build_authorize_url(settings, SocialPlatform.INSTAGRAM, "state-value")
    query = parse_qs(urlsplit(login).query)
    assert query["state"] == ["state-value"]
    assert query["client_id"] == ["ig-app"]
    assert query["redirect_uri"] == [CALLBACK]
    assert query["scope"] == ["instagram_business_basic,instagram_business_content_publish"]

    def handler(request: httpx.Request) -> httpx.Response:
        assert "meta-secret" not in str(request.url)
        if request.url == social_upload.INSTAGRAM_TOKEN:
            assert request.headers["content-type"].startswith("multipart/form-data")
            assert b"meta-secret" not in request.content
            for key, value in (
                ("code", "grant"),
                ("client_id", "ig-app"),
                ("client_secret", "ig-secret"),
                ("grant_type", "authorization_code"),
                ("redirect_uri", CALLBACK),
            ):
                assert f'name="{key}"\r\n\r\n{value}\r\n'.encode() in request.content
            token = {
                "access_token": "short",
                "user_id": 100,
                "permissions": query["scope"][0],
            }
            return httpx.Response(200, json={"data": [token]} if wrapped else token)
        if request.url.path == "/access_token":
            assert request.url.params["client_secret"] == "ig-secret"
            assert request.url.params["grant_type"] == "ig_exchange_token"
            assert request.url.params["access_token"] == "short"
            return httpx.Response(200, json={"access_token": "long", "expires_in": 5184000})
        assert request.url.path.endswith("/me")
        assert request.headers["Authorization"] == "Bearer long"
        if wrapped:
            raise httpx.ReadTimeout("Optional profile lookup failed")
        return httpx.Response(200, json={"user_id": "100", "username": "creator"})

    _mock_instagram(monkeypatch, handler)
    result = await social_upload.exchange_instagram_code(
        settings, code="grant#_", redirect_uri=CALLBACK
    )
    assert result.access_token == "long"
    assert result.external_account_id == "100"
    assert result.display_name == ("Instagram" if wrapped else "creator")
    assert result.token_expires_at > datetime.now(UTC) + timedelta(days=59)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body", "hint"),
    [
        (400, {"error_message": "redirect_uri mismatch, secret=private"}, "URL de redirection"),
        (400, {"error": {"message": "Invalid client secret=private"}}, "identifiant"),
        (
            200,
            {"access_token": "private", "permissions": ["instagram_business_basic"]},
            "autorisez",
        ),
        (503, {}, "temporairement"),
    ],
)
async def test_instagram_login_provides_safe_connection_errors(
    monkeypatch: pytest.MonkeyPatch, status: int, body: dict[str, object], hint: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == social_upload.INSTAGRAM_TOKEN
        return httpx.Response(status, json=body)

    _mock_instagram(monkeypatch, handler)
    with pytest.raises(social_upload.UploadManualRequired, match=hint) as exc:
        await social_upload.exchange_instagram_code(
            _settings(), code="grant", redirect_uri=CALLBACK
        )
    assert "private" not in exc.value.message


@pytest.mark.asyncio
async def test_instagram_job_resumes_container_and_does_not_repost_after_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    states = iter(["IN_PROGRESS", "FINISHED", "PUBLISHED"])
    published = 0
    url = "https://media.example/clip.mp4?sig=abc%2B&expires=123"

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal published
        assert request.url.host == "graph.instagram.com"
        assert request.headers["Authorization"] == "Bearer user-token"
        if request.url.path.endswith("/creator/media"):
            assert json.loads(request.content) == {
                "media_type": "REELS",
                "caption": "Hello",
                "video_url": url,
                "share_to_feed": True,
            }
            return httpx.Response(200, json={"id": "container"})
        if request.url.path.endswith("/container"):
            return httpx.Response(200, json={"status_code": next(states)})
        assert request.url.path.endswith("/creator/media_publish")
        assert json.loads(request.content) == {"creation_id": "container"}
        published += 1
        raise httpx.ReadTimeout("No response after publishing")

    _mock_instagram(monkeypatch, handler)
    result = await social_upload.upload_clip(
        _settings(),
        platform=SocialPlatform.INSTAGRAM,
        access_token="user-token",
        refresh_token=None,
        external_account_id="creator",
        title="Hello",
        description="",
        video_url=url,
    )
    assert result.pending
    assert result.external_post_id == "container"
    poll = partial(social_upload.finish_instagram_reel, "user-token", "container", "creator")
    assert (await poll()).pending
    assert not published
    with pytest.raises(httpx.ReadTimeout):
        await poll()
    assert not (await poll()).pending
    assert published == 1


@pytest.mark.asyncio
async def test_permalink_failure_does_not_retry_a_published_reel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/container"):
            return httpx.Response(200, json={"status_code": "FINISHED"})
        if request.url.path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "media"})
        raise httpx.ConnectTimeout("Missing permalink")

    _mock_instagram(monkeypatch, handler)
    result = await social_upload.finish_instagram_reel("token", "container", "creator")
    assert result.external_post_id == "media"
    assert result.external_url == ""
    assert not result.pending


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (400, {"error": {"code": 190}}, social_upload.UploadManualRequired),
        (400, {"error": {"error_subcode": 2207027}}, social_upload.UploadTransientError),
        (200, {"status_code": "ERROR"}, social_upload.UploadManualRequired),
        (429, {}, social_upload.UploadTransientError),
        (503, {}, social_upload.UploadTransientError),
    ],
)
async def test_instagram_status_errors(
    monkeypatch: pytest.MonkeyPatch, status: int, body: dict[str, object], expected: type[Exception]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(status, json=body)

    _mock_instagram(monkeypatch, handler)
    with pytest.raises(expected):
        await social_upload.finish_instagram_reel("token", "container", "creator")
