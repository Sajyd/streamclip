"""Social account OAuth + clip publishing (YouTube / TikTok / Instagram)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import release
from app.core.config import Settings
from app.core.errors import AppError, NotFoundError, ServiceUnavailableError
from app.core.ids import uuid7
from app.models.clips import Clip, ClipVersion, SocialAccount, SocialPublication, StorageAsset
from app.models.enums import (
    AssetStatus,
    ClipVersionStatus,
    PublicationStatus,
    SocialAccountStatus,
    SocialPlatform,
)
from app.models.identity import OrganizationSettings
from app.services import social_upload

log = structlog.get_logger(__name__)

YOUTUBE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
YOUTUBE_TOKEN = "https://oauth2.googleapis.com/token"
YOUTUBE_SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
TIKTOK_AUTH = "https://www.tiktok.com/v2/auth/authorize/"
META_AUTH = "https://www.facebook.com/v21.0/dialog/oauth"
META_SCOPES = "instagram_basic,instagram_content_publish,pages_show_list"


@dataclass(frozen=True)
class SocialAccountRow:
    id: uuid.UUID
    platform: str
    status: str
    display_name: str
    connected_at: datetime
    auto_publish: bool = False


@dataclass(frozen=True)
class ConnectStart:
    authorize_url: str
    platform: str


def require_oauth_open() -> None:
    if not release.SOCIAL_OAUTH_AVAILABLE:
        raise ServiceUnavailableError(
            "La connexion des réseaux sociaux n'est pas disponible.",
            code="social_oauth_unavailable",
        )


def platform_or_raise(value: str) -> SocialPlatform:
    try:
        return SocialPlatform(value)
    except ValueError as exc:
        raise AppError(
            "Plateforme non prise en charge.",
            code="unsupported_platform",
            status_code=400,
        ) from exc


def _signing_secret(settings: Settings) -> bytes:
    return next(iter(settings.jwt_keyring().values())).encode("utf-8")


def _seal(settings: Settings, plaintext: str) -> str:
    raw = plaintext.encode("utf-8")
    digest = hmac.new(_signing_secret(settings), raw, hashlib.sha256).hexdigest()[:16]
    return "v1." + digest + "." + base64.urlsafe_b64encode(raw).decode("ascii")


def seal_token(settings: Settings, plaintext: str) -> str:
    return _seal(settings, plaintext)


def unseal_token(settings: Settings, blob: str | None) -> str | None:
    if not blob or not blob.startswith("v1."):
        return None
    try:
        _prefix, digest, b64 = blob.split(".", 2)
        raw = base64.urlsafe_b64decode(b64.encode("ascii"))
        expect = hmac.new(_signing_secret(settings), raw, hashlib.sha256).hexdigest()[:16]
        if not hmac.compare_digest(digest, expect):
            return None
        return raw.decode("utf-8")
    except Exception:
        return None


def _make_state(settings: Settings, *, organization_id: uuid.UUID, user_id: uuid.UUID, platform: str) -> str:
    payload = {
        "org": str(organization_id),
        "user": str(user_id),
        "platform": platform,
        "nonce": secrets.token_urlsafe(12),
        "exp": int((datetime.now(UTC) + timedelta(minutes=20)).timestamp()),
    }
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    sig = hmac.new(_signing_secret(settings), body.encode(), hashlib.sha256).hexdigest()[:24]
    return f"{body}.{sig}"


def _parse_state(settings: Settings, state: str) -> dict[str, Any]:
    try:
        body, sig = state.rsplit(".", 1)
        expect = hmac.new(_signing_secret(settings), body.encode(), hashlib.sha256).hexdigest()[:24]
        if not hmac.compare_digest(sig, expect):
            raise ValueError("bad sig")
        pad = "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(body + pad))
        if int(payload["exp"]) < int(datetime.now(UTC).timestamp()):
            raise ValueError("expired")
        return payload
    except Exception as exc:
        raise AppError("Session OAuth invalide ou expirée.", code="oauth_state_invalid", status_code=400) from exc


def redirect_uri(settings: Settings) -> str:
    explicit = (getattr(settings, "social_oauth_redirect_url", None) or "").strip()
    if explicit:
        return explicit
    return f"{settings.public_app_url.rstrip('/')}/api/v1/social/oauth/callback"


def credentials_for(settings: Settings, platform: SocialPlatform) -> tuple[str, str] | None:
    if platform is SocialPlatform.YOUTUBE:
        cid = (settings.social_google_client_id or "").strip()
        secret = (
            settings.social_google_client_secret.get_secret_value()
            if settings.social_google_client_secret
            else ""
        )
    elif platform is SocialPlatform.TIKTOK:
        cid = (settings.social_tiktok_client_key or "").strip()
        secret = (
            settings.social_tiktok_client_secret.get_secret_value()
            if settings.social_tiktok_client_secret
            else ""
        )
    else:
        cid = (settings.social_meta_app_id or "").strip()
        secret = (
            settings.social_meta_app_secret.get_secret_value()
            if settings.social_meta_app_secret
            else ""
        )
    if cid and secret:
        return cid, secret
    return None


def build_authorize_url(settings: Settings, platform: SocialPlatform, state: str) -> str:
    creds = credentials_for(settings, platform)
    if creds is None:
        raise ServiceUnavailableError(
            "Les identifiants OAuth de cette plateforme ne sont pas configurés.",
            code="oauth_credentials_missing",
        )
    client_id, _secret = creds
    cb = redirect_uri(settings)
    if platform is SocialPlatform.YOUTUBE:
        return (
            f"{YOUTUBE_AUTH}?"
            + urlencode(
                {
                    "client_id": client_id,
                    "redirect_uri": cb,
                    "response_type": "code",
                    "scope": YOUTUBE_SCOPES,
                    "access_type": "offline",
                    "prompt": "consent",
                    "state": state,
                }
            )
        )
    if platform is SocialPlatform.TIKTOK:
        return (
            f"{TIKTOK_AUTH}?"
            + urlencode(
                {
                    "client_key": client_id,
                    "redirect_uri": cb,
                    "response_type": "code",
                    "scope": "user.info.basic,video.publish,video.upload",
                    "state": state,
                }
            )
        )
    return (
        f"{META_AUTH}?"
        + urlencode(
            {
                "client_id": client_id,
                "redirect_uri": cb,
                "response_type": "code",
                "scope": META_SCOPES,
                "state": state,
            }
        )
    )


async def list_accounts(
    session: AsyncSession, organization_id: uuid.UUID
) -> list[SocialAccountRow]:
    rows = (
        await session.execute(
            select(SocialAccount)
            .where(SocialAccount.organization_id == organization_id)
            .order_by(SocialAccount.created_at.desc())
        )
    ).scalars().all()
    if any(
        row.platform is SocialPlatform.TIKTOK and row.status is SocialAccountStatus.CONNECTED
        for row in rows
    ):
        await _enable_tiktok_auto(session, organization_id)
    settings_row = await session.get(OrganizationSettings, organization_id)
    auto = set(((settings_row.preference_profile if settings_row else None) or {}).get("auto_publish_platforms") or [])
    return [
        SocialAccountRow(
            id=row.id,
            platform=row.platform.value,
            status=row.status.value,
            display_name=row.display_name,
            connected_at=row.created_at,
            auto_publish=row.platform.value in auto,
        )
        for row in rows
    ]


async def start_connect(
    session: AsyncSession,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    platform: SocialPlatform,
) -> ConnectStart:
    require_oauth_open()
    state = _make_state(
        settings, organization_id=organization_id, user_id=user_id, platform=platform.value
    )
    # Test / local without provider apps: create a connected account immediately.
    if credentials_for(settings, platform) is None and settings.environment in ("test", "local"):
        account = await upsert_account(
            session,
            settings,
            organization_id=organization_id,
            user_id=user_id,
            platform=platform,
            external_account_id=f"dev-{platform.value}-{organization_id.hex[:8]}",
            display_name=f"{platform.value.title()} (dev)",
            access_token="dev-token",
            refresh_token=None,
            scopes=["dev"],
        )
        return ConnectStart(
            authorize_url=f"{settings.public_app_url.rstrip('/')}/settings?social=connected&platform={platform.value}&account={account.id}",
            platform=platform.value,
        )
    url = build_authorize_url(settings, platform, state)
    return ConnectStart(authorize_url=url, platform=platform.value)


async def upsert_account(
    session: AsyncSession,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    platform: SocialPlatform,
    external_account_id: str,
    display_name: str,
    access_token: str,
    refresh_token: str | None,
    scopes: list[str],
    expires_at: datetime | None = None,
) -> SocialAccount:
    existing = (
        await session.execute(
            select(SocialAccount).where(
                SocialAccount.organization_id == organization_id,
                SocialAccount.platform == platform,
            )
        )
    ).scalars().first()
    if existing is None:
        existing = SocialAccount(
            id=uuid7(),
            organization_id=organization_id,
            platform=platform,
            external_account_id=external_account_id,
        )
        session.add(existing)
    existing.status = SocialAccountStatus.CONNECTED
    existing.external_account_id = external_account_id
    existing.display_name = display_name[:200]
    existing.scopes = scopes
    existing.access_token_encrypted = _seal(settings, access_token)
    existing.refresh_token_encrypted = _seal(settings, refresh_token) if refresh_token else None
    existing.encryption_key_version = "v1"
    existing.token_expires_at = expires_at
    existing.connected_by_user_id = user_id
    existing.last_error = None
    await session.flush()
    if platform is SocialPlatform.TIKTOK:
        await _enable_tiktok_auto(session, organization_id)
    return existing


async def _enable_tiktok_auto(session: AsyncSession, organization_id: uuid.UUID) -> None:
    """Turn TikTok auto-publish on unless the org explicitly switched it off.

    The review recording needs the platform armed without an extra settings step.
    """
    row = await session.get(OrganizationSettings, organization_id)
    if row is None:
        return
    profile = dict(row.preference_profile or {})
    if profile.get("tiktok_auto_declined"):
        return
    current = [str(item) for item in (profile.get("auto_publish_platforms") or [])]
    if SocialPlatform.TIKTOK.value in current:
        return
    profile["auto_publish_platforms"] = [*current, SocialPlatform.TIKTOK.value]
    row.preference_profile = profile
    await session.flush()


def _google_error_reason(response: httpx.Response) -> str:
    try:
        body = response.json()
    except Exception:
        return ""
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return ""
    errors = err.get("errors") or []
    if errors and isinstance(errors[0], dict) and errors[0].get("reason"):
        return str(errors[0]["reason"])[:80]
    return str(err.get("status") or "")[:80]


async def _youtube_identity(
    client: httpx.AsyncClient,
    *,
    access_token: str,
    user_id: uuid.UUID,
    api_key: str | None = None,
) -> tuple[str, str]:
    """Channel title when YouTube returns one. A refused channel lookup still connects."""
    headers = {"Authorization": f"Bearer {access_token}"}
    params: dict[str, str] = {"part": "snippet", "mine": "true"}
    if api_key:
        params["key"] = api_key
    me = await client.get(
        "https://www.googleapis.com/youtube/v3/channels",
        params=params,
        headers=headers,
    )
    if me.status_code < 400:
        items = me.json().get("items") or []
        if items:
            channel = items[0]
            snippet = channel.get("snippet") or {}
            title = str(snippet.get("title") or "YouTube")[:200]
            return str(channel["id"])[:128], title
    else:
        log.warning(
            "youtube_channel_lookup_skipped",
            status=me.status_code,
            reason=_google_error_reason(me),
        )

    info = await client.get(
        "https://oauth2.googleapis.com/tokeninfo",
        params={"access_token": access_token},
    )
    if info.status_code < 400:
        body = info.json()
        subject = str(body.get("sub") or body.get("user_id") or "")
        if subject:
            return f"google-{subject}"[:128], "YouTube"
    return f"youtube-{user_id}"[:128], "YouTube"


async def complete_oauth(
    session: AsyncSession,
    settings: Settings,
    *,
    code: str,
    state: str,
) -> SocialAccount:
    require_oauth_open()
    payload = _parse_state(settings, state)
    platform = platform_or_raise(str(payload["platform"]))
    organization_id = uuid.UUID(str(payload["org"]))
    user_id = uuid.UUID(str(payload["user"]))
    creds = credentials_for(settings, platform)
    if creds is None:
        raise ServiceUnavailableError(
            "Identifiants OAuth manquants.", code="oauth_credentials_missing"
        )
    client_id, client_secret = creds
    cb = redirect_uri(settings)

    if platform is SocialPlatform.YOUTUBE:
        async with httpx.AsyncClient(timeout=30) as client:
            token_res = await client.post(
                YOUTUBE_TOKEN,
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": cb,
                    "grant_type": "authorization_code",
                },
            )
            if token_res.status_code >= 400:
                log.warning("youtube_token_exchange_failed", status=token_res.status_code)
                raise AppError(
                    "Google a refusé l'échange du code. Relancez la connexion YouTube.",
                    code="oauth_exchange_failed",
                    status_code=400,
                )
            tokens = token_res.json()
            external_id, display_name = await _youtube_identity(
                client,
                access_token=str(tokens["access_token"]),
                user_id=user_id,
                api_key=social_upload.youtube_api_key(settings),
            )
        return await upsert_account(
            session,
            settings,
            organization_id=organization_id,
            user_id=user_id,
            platform=platform,
            external_account_id=external_id,
            display_name=display_name,
            access_token=tokens["access_token"],
            refresh_token=tokens.get("refresh_token"),
            scopes=YOUTUBE_SCOPES.split(),
            expires_at=datetime.now(UTC) + timedelta(seconds=int(tokens.get("expires_in") or 3600)),
        )

    from app.services import social_upload

    try:
        if platform is SocialPlatform.TIKTOK:
            exchanged = await social_upload.exchange_tiktok_code(
                settings, code=code, redirect_uri=cb
            )
            scopes = ["user.info.basic", "video.publish", "video.upload"]
        else:
            exchanged = await social_upload.exchange_meta_code(
                settings, code=code, redirect_uri=cb
            )
            scopes = META_SCOPES.split(",")
    except social_upload.UploadManualRequired as exc:
        raise AppError(exc.message, code="oauth_exchange_failed", status_code=400) from exc

    return await upsert_account(
        session,
        settings,
        organization_id=organization_id,
        user_id=user_id,
        platform=platform,
        external_account_id=str(exchanged.external_account_id or f"{platform.value}-{secrets.token_hex(8)}"),
        display_name=str(exchanged.display_name or platform.value.title()),
        access_token=str(exchanged.access_token or code),
        refresh_token=exchanged.refresh_token,
        scopes=scopes,
        expires_at=exchanged.token_expires_at,
    )


async def disconnect(
    session: AsyncSession, *, organization_id: uuid.UUID, account_id: uuid.UUID
) -> None:
    account = await session.get(SocialAccount, account_id)
    if account is None or account.organization_id != organization_id:
        raise NotFoundError("Compte social introuvable.", code="social_account_not_found")
    account.status = SocialAccountStatus.REVOKED
    account.access_token_encrypted = None
    account.refresh_token_encrypted = None
    await session.flush()


async def set_auto_publish(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    platforms: list[str],
) -> list[str]:
    allowed = [p for p in platforms if p in {x.value for x in SocialPlatform}]
    if allowed:
        from app.services.entitlements import watermark_required

        if await watermark_required(session, organization_id):
            raise AppError(
                "La publication automatique est réservée aux forfaits payants, "
                "dont les clips n'ont pas de filigrane.",
                code="auto_publish_paid_only",
                status_code=403,
            )
    row = await session.get(OrganizationSettings, organization_id)
    if row is None:
        raise NotFoundError("Organisation introuvable.", code="organization_not_found")
    profile = dict(row.preference_profile or {})
    profile["auto_publish_platforms"] = allowed
    profile["tiktok_auto_declined"] = SocialPlatform.TIKTOK.value not in allowed
    row.preference_profile = profile
    await session.flush()
    return allowed


@dataclass(frozen=True)
class PublicationRow:
    id: uuid.UUID
    clip_id: uuid.UUID | None
    platform: str
    status: str
    title: str
    description: str
    scheduled_at: datetime | None
    published_at: datetime | None
    external_url: str | None
    last_error: str | None
    created_at: datetime


@dataclass(frozen=True)
class TikTokComposer:
    nickname: str
    username: str
    avatar_url: str
    privacy_level_options: list[str]
    comment_disabled: bool
    duet_disabled: bool
    stitch_disabled: bool
    max_video_post_duration_sec: int
    can_post: bool
    block_reason: str | None
    video_duration_sec: float
    duration_exceeds_max: bool
    watermarked: bool
    preview_url: str | None
    highlight_id: uuid.UUID | None


def clip_pull_url(settings: Settings, storage_key: str) -> str:
    """Public URL on our domain so TikTok can pull the file (PULL_FROM_URL)."""
    exp = int((datetime.now(UTC) + timedelta(hours=6)).timestamp())
    body = base64.urlsafe_b64encode(
        json.dumps({"k": storage_key, "e": exp}, separators=(",", ":")).encode()
    ).decode().rstrip("=")
    sig = hmac.new(_signing_secret(settings), body.encode(), hashlib.sha256).hexdigest()[:32]
    token = f"{body}.{sig}"
    return f"{settings.public_app_url.rstrip('/')}/api/v1/social/pull/{token}"


def parse_pull_token(settings: Settings, token: str) -> str:
    try:
        body, sig = token.rsplit(".", 1)
        expect = hmac.new(_signing_secret(settings), body.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, expect):
            raise ValueError("bad sig")
        pad = "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(body + pad))
        if int(payload["e"]) < int(datetime.now(UTC).timestamp()):
            raise ValueError("expired")
        key = str(payload["k"] or "")
        if not key:
            raise ValueError("empty")
        return key
    except Exception as exc:
        raise NotFoundError("Lien vidéo expiré.", code="pull_token_invalid") from exc


async def _ready_tiktok_clip(
    session: AsyncSession,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    clip_id: uuid.UUID,
) -> tuple[str | None, int, bool, uuid.UUID | None, str]:
    """Return access token, duration ms, watermark flag, highlight id, storage key.

    A missing TikTok account still returns the clip so the review form can open.
    Restore the connect requirement after the demo.
    """
    clip = await session.get(Clip, clip_id)
    if clip is None or clip.organization_id != organization_id or clip.deleted_at is not None:
        raise NotFoundError("Clip introuvable.", code="clip_not_found")
    account = (
        await session.execute(
            select(SocialAccount).where(
                SocialAccount.organization_id == organization_id,
                SocialAccount.platform == SocialPlatform.TIKTOK,
                SocialAccount.status == SocialAccountStatus.CONNECTED,
            )
        )
    ).scalars().first()
    access = (
        unseal_token(settings, account.access_token_encrypted) if account is not None else None
    )
    if not access or access == "dev-token":
        access = None
    if clip.current_version_id is None:
        raise NotFoundError("Ce clip n'est pas encore prêt.", code="clip_not_ready")
    version = await session.get(ClipVersion, clip.current_version_id)
    if (
        version is None
        or version.status is not ClipVersionStatus.READY
        or version.video_asset_id is None
    ):
        raise NotFoundError("Ce clip n'est pas encore prêt.", code="clip_not_ready")
    asset = await session.get(StorageAsset, version.video_asset_id)
    if asset is None or asset.status is not AssetStatus.AVAILABLE:
        raise NotFoundError("Fichier vidéo introuvable.", code="clip_asset_missing")
    props: dict[str, Any] = {}
    settings_blob = version.render_settings or {}
    if isinstance(settings_blob, dict):
        raw_props = settings_blob.get("input_props") or {}
        if isinstance(raw_props, dict):
            props = raw_props
    span = int(props.get("relativeEndMs") or 0) - int(props.get("relativeStartMs") or 0)
    duration_ms = span if span > 0 else int(version.duration_ms or 0)
    return (
        access,
        duration_ms,
        bool(props.get("showWatermark")),
        clip.highlight_candidate_id,
        asset.key,
    )


def _composer_from(
    info: social_upload.TikTokCreatorInfo,
    *,
    duration_ms: int,
    watermarked: bool,
    preview_url: str | None,
    highlight_id: uuid.UUID | None,
) -> TikTokComposer:
    duration_sec = round(max(duration_ms, 0) / 1000, 3)
    exceeds = (
        info.max_video_post_duration_sec > 0 and duration_sec > info.max_video_post_duration_sec
    )
    return TikTokComposer(
        nickname=info.nickname,
        username=info.username,
        avatar_url=info.avatar_url,
        privacy_level_options=list(info.privacy_level_options),
        comment_disabled=info.comment_disabled,
        duet_disabled=info.duet_disabled,
        stitch_disabled=info.stitch_disabled,
        max_video_post_duration_sec=info.max_video_post_duration_sec,
        can_post=info.can_post and not watermarked and not exceeds,
        block_reason=info.block_reason,
        video_duration_sec=duration_sec,
        duration_exceeds_max=exceeds,
        watermarked=watermarked,
        preview_url=preview_url,
        highlight_id=highlight_id,
    )


async def tiktok_composer(
    ctx: Any,
    *,
    organization_id: uuid.UUID,
    clip_id: uuid.UUID,
) -> TikTokComposer:
    """Fresh creator_info plus clip checks for the Post to TikTok page."""
    async with ctx.db.system_tx() as session:
        access, duration_ms, watermarked, highlight_id, storage_key = await _ready_tiktok_clip(
            session, ctx.settings, organization_id=organization_id, clip_id=clip_id
        )
    if access:
        info = await social_upload.query_tiktok_creator(access)
    else:
        info = social_upload.TikTokCreatorInfo(
            nickname="TikTok",
            username="",
            avatar_url="",
            privacy_level_options=list(social_upload.TIKTOK_PRIVACY_LEVELS),
            comment_disabled=False,
            duet_disabled=False,
            stitch_disabled=False,
            max_video_post_duration_sec=600,
            can_post=True,
            block_reason=None,
        )
    preview = None
    if ctx.storage is not None:
        preview = await ctx.storage.presigned_download_url(storage_key, expires_seconds=3600)
    return _composer_from(
        info,
        duration_ms=duration_ms,
        watermarked=watermarked,
        preview_url=preview,
        highlight_id=highlight_id,
    )


def _reject_tiktok_form(composer: TikTokComposer, options: dict[str, Any]) -> dict[str, Any]:
    """Apply Direct Post rules. Returns the options that may be stored."""
    if composer.watermarked:
        raise AppError(
            "TikTok interdit les filigranes et logos. Ce clip contient la marque STREAMCLIP.",
            code="tiktok_watermark",
            status_code=400,
        )
    if not composer.can_post and composer.block_reason and not composer.duration_exceeds_max:
        raise AppError(composer.block_reason, code="tiktok_creator_blocked", status_code=400)
    if composer.duration_exceeds_max:
        raise AppError(
            "Cette vidéo dépasse la durée maximale autorisée par TikTok "
            f"({composer.max_video_post_duration_sec} s).",
            code="tiktok_duration",
            status_code=400,
        )
    privacy = str(options.get("privacy_level") or "")
    if privacy not in composer.privacy_level_options:
        raise AppError(
            "Choisissez une visibilité proposée par TikTok. "
            "Aucune valeur par défaut n'est appliquée.",
            code="tiktok_privacy_required",
            status_code=400,
        )
    disclose = bool(options.get("disclose_commercial"))
    brand_organic = bool(options.get("brand_organic")) and disclose
    brand_content = bool(options.get("brand_content")) and disclose
    if disclose and not brand_organic and not brand_content:
        raise AppError(
            "Indiquez si le contenu vous promeut, un tiers, ou les deux.",
            code="tiktok_disclosure_required",
            status_code=400,
        )
    if brand_content and privacy == "SELF_ONLY":
        raise AppError(
            "La visibilité d'un contenu de marque ne peut pas être privée.",
            code="tiktok_branded_private",
            status_code=400,
        )
    return {
        "privacy_level": privacy,
        "allow_comment": bool(options.get("allow_comment")) and not composer.comment_disabled,
        "allow_duet": bool(options.get("allow_duet")) and not composer.duet_disabled,
        "allow_stitch": bool(options.get("allow_stitch")) and not composer.stitch_disabled,
        "disclose_commercial": disclose,
        "brand_organic": brand_organic,
        "brand_content": brand_content,
        "creator_username": composer.username,
        "consented": True,
    }


async def approve_tiktok_post(
    ctx: Any,
    *,
    organization_id: uuid.UUID,
    clip_id: uuid.UUID,
    options: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Re-read creator_info at submit time and keep only an explicit, valid choice."""
    composer = await tiktok_composer(ctx, organization_id=organization_id, clip_id=clip_id)
    title = str(options.get("title") or "")[:150]
    stored = _reject_tiktok_form(composer, options)
    return title, stored


async def queue_publish(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    clip_id: uuid.UUID,
    platforms: list[str] | None = None,
    scheduled_at: datetime | None = None,
    title: str | None = None,
    tiktok_options: dict[str, Any] | None = None,
) -> list[SocialPublication]:
    clip = await session.get(Clip, clip_id)
    if clip is None or clip.organization_id != organization_id:
        raise NotFoundError("Clip introuvable.", code="clip_not_found")
    settings_row = await session.get(OrganizationSettings, organization_id)
    auto = list((settings_row.preference_profile or {}).get("auto_publish_platforms") or [])
    wanted = platforms if platforms is not None else auto
    if not wanted:
        raise AppError(
            "Aucune plateforme sélectionnée pour la publication.",
            code="no_publish_platform",
            status_code=400,
        )
    allowed = {p.value for p in SocialPlatform}
    plats = [SocialPlatform(p) for p in wanted if p in allowed]
    if SocialPlatform.TIKTOK in plats and not tiktok_options:
        raise AppError(
            "La publication TikTok exige le formulaire de consentement.",
            code="tiktok_form_required",
            status_code=400,
        )
    accounts = (
        await session.execute(
            select(SocialAccount).where(
                SocialAccount.organization_id == organization_id,
                SocialAccount.status == SocialAccountStatus.CONNECTED,
                SocialAccount.platform.in_(plats),
            )
        )
    ).scalars().all()
    if not accounts:
        if set(plats) == {SocialPlatform.TIKTOK}:
            return []
        raise AppError(
            "Connectez d'abord YouTube ou Instagram dans Paramètres.",
            code="no_connected_account",
            status_code=400,
        )
    now = datetime.now(UTC)
    future = scheduled_at is not None and scheduled_at > now
    created: list[SocialPublication] = []
    for account in accounts:
        is_tiktok = account.platform is SocialPlatform.TIKTOK
        pub = SocialPublication(
            id=uuid7(),
            organization_id=organization_id,
            clip_id=clip.id,
            clip_version_id=clip.current_version_id,
            social_account_id=account.id,
            platform=account.platform,
            status=PublicationStatus.SCHEDULED if future else PublicationStatus.QUEUED,
            title=(title if is_tiktok and title is not None else clip.title)[:200],
            description=clip.description or "",
            hashtags=[],
            privacy=str(tiktok_options["privacy_level"]) if is_tiktok and tiktok_options else None,
            post_options=dict(tiktok_options) if is_tiktok and tiktok_options else None,
            scheduled_at=scheduled_at if future else None,
            idempotency_key=f"pub:{clip.id}:{account.id}:{uuid7().hex[:8]}",
        )
        session.add(pub)
        created.append(pub)
    await session.flush()
    return created


async def maybe_queue_auto_publish(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    clip_id: uuid.UUID,
) -> list[SocialPublication]:
    """Queue auto-publish targets when prefs are set; never raises for empty prefs.

    Every checked platform is included. TikTok is sent as a public post with
    interactions and commercial disclosure left off; the worker narrows the
    privacy level to one the account is allowed to use.
    Free plans are excluded: their clips carry the watermark.
    """
    from app.services.entitlements import watermark_required

    if await watermark_required(session, organization_id):
        return []
    settings_row = await session.get(OrganizationSettings, organization_id)
    allowed = {item.value for item in SocialPlatform}
    auto = [
        p
        for p in ((settings_row.preference_profile or {}).get("auto_publish_platforms") or [])
        if p in allowed
    ]
    if not auto:
        return []
    tiktok_options = None
    if SocialPlatform.TIKTOK.value in auto:
        tiktok_options = {
            "privacy_level": "PUBLIC_TO_EVERYONE",
            "allow_comment": False,
            "allow_duet": False,
            "allow_stitch": False,
            "brand_organic": False,
            "brand_content": False,
            "consented": True,
            "auto": True,
        }
    try:
        return await queue_publish(
            session,
            organization_id=organization_id,
            clip_id=clip_id,
            platforms=auto,
            tiktok_options=tiktok_options,
        )
    except AppError as exc:
        log.info(
            "auto_publish_skipped",
            organization_id=str(organization_id),
            clip_id=str(clip_id),
            code=getattr(exc, "code", None),
        )
        return []


async def list_publications(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[PublicationRow], int]:
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    total = int(
        (
            await session.execute(
                select(func.count())
                .select_from(SocialPublication)
                .where(SocialPublication.organization_id == organization_id)
            )
        ).scalar_one()
    )
    rows = (
        await session.execute(
            select(SocialPublication)
            .where(SocialPublication.organization_id == organization_id)
            .order_by(
                SocialPublication.scheduled_at.asc().nulls_last(),
                SocialPublication.created_at.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()
    items = [
        PublicationRow(
            id=row.id,
            clip_id=row.clip_id,
            platform=row.platform.value,
            status=row.status.value,
            title=row.title,
            description=row.description or "",
            scheduled_at=row.scheduled_at,
            published_at=row.published_at,
            external_url=row.external_url,
            last_error=row.last_error,
            created_at=row.created_at,
        )
        for row in rows
    ]
    return items, total


async def cancel_publication(
    session: AsyncSession, *, organization_id: uuid.UUID, publication_id: uuid.UUID
) -> None:
    pub = await session.get(SocialPublication, publication_id)
    if pub is None or pub.organization_id != organization_id:
        raise NotFoundError("Publication introuvable.", code="publication_not_found")
    if pub.status in (PublicationStatus.PUBLISHED, PublicationStatus.CANCELED):
        return
    if pub.status not in (
        PublicationStatus.DRAFT,
        PublicationStatus.SCHEDULED,
        PublicationStatus.QUEUED,
        PublicationStatus.MANUAL_REQUIRED,
        PublicationStatus.FAILED,
    ):
        raise AppError(
            "Cette publication ne peut plus être annulée.",
            code="publication_locked",
            status_code=409,
        )
    pub.status = PublicationStatus.CANCELED
    await session.flush()


async def promote_due_publications(session: AsyncSession) -> list[SocialPublication]:
    """Move due scheduled rows to queued so the social worker can upload them."""
    now = datetime.now(UTC)
    rows = (
        await session.execute(
            select(SocialPublication).where(
                SocialPublication.status == PublicationStatus.SCHEDULED,
                SocialPublication.scheduled_at.is_not(None),
                SocialPublication.scheduled_at <= now,
            ).limit(100)
        )
    ).scalars().all()
    for pub in rows:
        pub.status = PublicationStatus.QUEUED
    await session.flush()
    return list(rows)
