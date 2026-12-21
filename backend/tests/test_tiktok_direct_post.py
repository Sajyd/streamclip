"""A TikTok transfer can be accepted well before a post becomes public."""

import json
from collections.abc import Callable
from functools import partial

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.models.enums import SocialPlatform
from app.services import social_upload


def _settings() -> Settings:
    return Settings(
        database_url=SecretStr("postgresql://example.test/local"),
        jwt_signing_keys=SecretStr("test:" + "x" * 40),
        social_tiktok_client_key="key",
        social_tiktok_client_secret=SecretStr("secret"),
    )


def _mock_tiktok(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> None:
    client = partial(httpx.AsyncClient, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(social_upload.httpx, "AsyncClient", client)


async def _upload(url: str = "", privacy: str = "PUBLIC_TO_EVERYONE") -> social_upload.UploadResult:
    return await social_upload.upload_clip(
        _settings(),
        platform=SocialPlatform.TIKTOK,
        access_token="access",
        refresh_token=None,
        external_account_id="account",
        title="Clip",
        description="",
        tiktok=social_upload.TikTokPost(
            title="Clip",
            privacy_level=privacy,
            allow_comment=False,
            allow_duet=False,
            allow_stitch=False,
            brand_organic=False,
            brand_content=False,
            creator_username="creator",
            video_bytes=b"" if url else b"video",
            video_url=url,
        ),
    )


@pytest.mark.asyncio
async def test_hosted_clip_only_submits_verified_url(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "https://media.example/clip.mp4?sig=abc%2B&expires=123"
    submitted = []

    def handler(request: httpx.Request) -> httpx.Response:
        submitted.append(str(request.url))
        payload = json.loads(request.content)
        assert payload["source_info"] == {"source": "PULL_FROM_URL", "video_url": url}
        assert payload["post_info"]["privacy_level"] == "PUBLIC_TO_EVERYONE"
        return httpx.Response(200, json={"data": {"publish_id": "p1"}, "error": {"code": "ok"}})

    _mock_tiktok(monkeypatch, handler)
    result = await _upload(url)
    assert result.external_post_id == "p1"
    assert result.pending
    assert result.external_url == ""
    assert submitted == [social_upload.TIKTOK_INIT]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("http_status", "code", "expected"),
    [
        (400, "url_ownership_unverified", social_upload.UploadManualRequired),
        (403, "scope_not_authorized", social_upload.UploadManualRequired),
        (429, "rate_limit_exceeded", social_upload.UploadTransientError),
        (503, "", social_upload.UploadTransientError),
        (200, "internal_error", social_upload.UploadTransientError),
    ],
)
async def test_tiktok_rejection_classifies_retryable_errors_without_leaking_urls(
    monkeypatch: pytest.MonkeyPatch, http_status: int, code: str, expected: type[Exception]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == social_upload.TIKTOK_INIT
        return httpx.Response(
            http_status, json={"error": {"code": code, "message": "media=https://private/secret"}}
        )

    _mock_tiktok(monkeypatch, handler)
    with pytest.raises(expected) as exc:
        await _upload("https://media.example/video")
    assert "secret" not in str(exc.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("poll", ["timeout", "malformed", "unauthorized", "rate-limit", "review"])
async def test_accepted_file_retains_publish_id_while_status_unavailable(
    monkeypatch: pytest.MonkeyPatch, poll: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == social_upload.TIKTOK_INIT:
            return httpx.Response(
                200, json={"data": {"publish_id": "p2", "upload_url": "https://upload.example"}}
            )
        if request.method == "PUT":
            return httpx.Response(201)
        assert request.url == social_upload.TIKTOK_STATUS
        if poll == "timeout":
            raise httpx.ReadTimeout("deadline")
        if poll == "malformed":
            return httpx.Response(200, text="unexpected")
        if poll == "unauthorized":
            return httpx.Response(401)
        if poll == "rate-limit":
            return httpx.Response(429)
        return httpx.Response(200, json={"data": {"status": "PUBLISH_COMPLETE"}})

    _mock_tiktok(monkeypatch, handler)
    result = await _upload()
    assert result.external_post_id == "p2"
    assert result.pending
    assert result.external_url == ""


def test_public_completion_requires_a_visible_video() -> None:
    complete = social_upload.tiktok_post_complete
    assert complete("PUBLISH_COMPLETE", "123", "PUBLIC_TO_EVERYONE")
    assert not complete("PUBLISH_COMPLETE", None, "PUBLIC_TO_EVERYONE")
    assert complete("PUBLISH_COMPLETE", None, "SELF_ONLY")
    assert not complete("SEND_TO_USER_INBOX", "123", "PUBLIC_TO_EVERYONE")


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["refresh", "creator", "status"])
async def test_tiktok_rate_limits_are_retryable(
    monkeypatch: pytest.MonkeyPatch, endpoint: str
) -> None:
    _mock_tiktok(monkeypatch, lambda _request: httpx.Response(429))
    with pytest.raises(social_upload.UploadTransientError):
        if endpoint == "refresh":
            await social_upload.refresh_tiktok_token(_settings(), refresh_token="refresh")
        elif endpoint == "creator":
            await social_upload.query_tiktok_creator("access")
        else:
            await social_upload.fetch_tiktok_status("access", "p1")


@pytest.mark.asyncio
async def test_tiktok_login_without_direct_post_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_tiktok(
        monkeypatch,
        lambda _request: httpx.Response(
            200, json={"access_token": "a", "refresh_token": "r", "scope": "video.upload"}
        ),
    )
    with pytest.raises(social_upload.UploadManualRequired, match="scope_not_authorized"):
        await social_upload.exchange_tiktok_code(
            _settings(), code="code", redirect_uri="https://app.example/callback"
        )
