import json
from types import SimpleNamespace

import httpx
import pytest

from app.models.enums import SocialPlatform
from app.services import social_upload


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        social_google_client_id="google-id",
        social_google_client_secret=SimpleNamespace(get_secret_value=lambda: "google-secret"),
        social_youtube_api_key=SimpleNamespace(get_secret_value=lambda: "yt-key-other-project"),
        social_tiktok_client_key=None,
        social_tiktok_client_secret=None,
        social_meta_app_id=None,
        social_meta_app_secret=None,
    )


@pytest.mark.asyncio
async def test_youtube_resumable_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    urls: list[str] = []
    bodies: list[bytes] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        urls.append(str(request.url))
        bodies.append(request.content)
        if "uploadType=resumable" in str(request.url) and request.method == "POST":
            return httpx.Response(
                200,
                headers={"Location": "https://www.googleapis.com/upload/session"},
            )
        if request.method == "PUT":
            return httpx.Response(200, json={"id": "abc123"})
        return httpx.Response(400, text="unexpected")

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(social_upload.httpx, "AsyncClient", fake_client)

    result = await social_upload.upload_clip(
        _settings(),  # type: ignore[arg-type]
        platform=SocialPlatform.YOUTUBE,
        access_token="token",
        refresh_token=None,
        external_account_id="yt-1",
        title="Moment <fort>",
        description="desc",
        video_bytes=b"fake-mp4",
    )
    assert result.external_post_id == "abc123"
    assert "shorts/abc123" in result.external_url
    assert "POST" in calls and "PUT" in calls
    assert urls
    assert "key=" not in urls[0]
    assert "yt-key-other-project" not in urls[0]
    posted = json.loads(bodies[0])
    assert posted["snippet"]["title"] == "Moment fort"
    assert "<" not in posted["snippet"]["title"]


@pytest.mark.asyncio
async def test_youtube_auth_error_is_manual(monkeypatch: pytest.MonkeyPatch) -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(social_upload.httpx, "AsyncClient", fake_client)

    with pytest.raises(social_upload.UploadManualRequired):
        await social_upload.upload_clip(
            _settings(),  # type: ignore[arg-type]
            platform=SocialPlatform.YOUTUBE,
            access_token="token",
            refresh_token=None,
            external_account_id="yt-1",
            title="x",
            description="",
            video_bytes=b"x",
        )


@pytest.mark.asyncio
async def test_youtube_metadata_400_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {
                    "message": (
                        "The API Key and the authentication credential "
                        "are from different projects."
                    ),
                    "errors": [{"reason": "badRequest"}],
                }
            },
        )

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(social_upload.httpx, "AsyncClient", fake_client)

    with pytest.raises(social_upload.UploadManualRequired, match="different projects"):
        await social_upload.upload_clip(
            _settings(),  # type: ignore[arg-type]
            platform=SocialPlatform.YOUTUBE,
            access_token="token",
            refresh_token=None,
            external_account_id="yt-1",
            title="x",
            description="",
            video_bytes=b"x",
        )


def test_tiktok_direct_post_uses_explicit_choices() -> None:
    post = social_upload.TikTokPost(
        title="Hello",
        privacy_level="SELF_ONLY",
        allow_comment=False,
        allow_duet=False,
        allow_stitch=False,
        brand_organic=False,
        brand_content=False,
        video_url="https://streamclip.fr/api/v1/social/pull/token",
    )
    body = social_upload.tiktok_init_payload(post)
    assert body["source_info"] == {
        "source": "PULL_FROM_URL",
        "video_url": post.video_url,
    }
    info = body["post_info"]
    assert info["privacy_level"] == "SELF_ONLY"
    assert info["title"] == "Hello"
    assert info["disable_comment"] is True
    assert info["disable_duet"] is True
    assert info["disable_stitch"] is True
    assert info["brand_organic_toggle"] is False
    assert info["brand_content_toggle"] is False

    opted_in = social_upload.tiktok_init_payload(
        social_upload.TikTokPost(
            title="Ad",
            privacy_level="PUBLIC_TO_EVERYONE",
            allow_comment=True,
            allow_duet=False,
            allow_stitch=True,
            brand_organic=False,
            brand_content=True,
            video_url=post.video_url,
        )
    )["post_info"]
    assert opted_in["disable_comment"] is False
    assert opted_in["disable_stitch"] is False
    assert opted_in["disable_duet"] is True
    assert opted_in["brand_content_toggle"] is True


def test_caption_helpers() -> None:
    assert social_upload.platform_needs_bytes(SocialPlatform.YOUTUBE) is True
    assert social_upload.platform_needs_bytes(SocialPlatform.INSTAGRAM) is False
    assert "Clip" in social_upload._caption("Clip", "body")
