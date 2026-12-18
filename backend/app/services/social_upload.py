"""Upload a rendered clip to YouTube / TikTok / Instagram."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import httpx
import structlog

from app.core.config import Settings
from app.models.enums import SocialPlatform

log = structlog.get_logger(__name__)

YOUTUBE_UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
YOUTUBE_TOKEN = "https://oauth2.googleapis.com/token"
TIKTOK_TOKEN = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_INIT = "https://open.tiktokapis.com/v2/post/publish/video/init/"
TIKTOK_INBOX = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
TIKTOK_CREATOR = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
TIKTOK_STATUS = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
TIKTOK_PRIVACY_LEVELS = (
    "PUBLIC_TO_EVERYONE",
    "MUTUAL_FOLLOW_FRIENDS",
    "FOLLOWER_OF_CREATOR",
    "SELF_ONLY",
)
META_GRAPH_VERSION = "v27.0"
INSTAGRAM_TOKEN = "https://api.instagram.com/oauth/access_token"
INSTAGRAM_LONG_LIVED = "https://graph.instagram.com/access_token"
INSTAGRAM_REFRESH = "https://graph.instagram.com/refresh_access_token"
INSTAGRAM_GRAPH = f"https://graph.instagram.com/{META_GRAPH_VERSION}"


@dataclass(frozen=True)
class UploadResult:
    external_post_id: str
    external_url: str
    access_token: str | None = None
    refresh_token: str | None = None
    token_expires_at: datetime | None = None
    external_account_id: str | None = None
    display_name: str | None = None
    # TikTok Direct Post stays in processing until status/fetch says PUBLISH_COMPLETE.
    pending: bool = False
    # Unaudited TikTok apps cannot direct-post to a public account. The file
    # is delivered to the creator inbox instead, and the user finishes in TikTok.
    inbox: bool = False


# TikTok FILE_UPLOAD: one request up to 64MB; larger files use 10MB chunks and
# total_chunk_count = floor(size / chunk), so the last PUT absorbs the remainder.
TIKTOK_MAX_SINGLE = 64 * 1024 * 1024
TIKTOK_CHUNK = 10 * 1024 * 1024


@dataclass(frozen=True)
class TikTokPost:
    """Choices the user made on the Direct Post form. No field has a silent default."""

    title: str
    privacy_level: str
    allow_comment: bool
    allow_duet: bool
    allow_stitch: bool
    brand_organic: bool
    brand_content: bool
    video_bytes: bytes
    creator_username: str = ""


@dataclass(frozen=True)
class TikTokCreatorInfo:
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


class UploadManualRequired(Exception):
    """Provider needs a human step (missing scopes, review, etc.)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UploadTransientError(Exception):
    """Retryable provider / network failure."""


async def refresh_youtube_token(
    settings: Settings,
    *,
    refresh_token: str,
) -> tuple[str, str | None, datetime | None]:
    """Return the new access token, a rotated refresh token when Google sends one, and expiry."""
    creds = _google_creds(settings)
    if creds is None:
        raise UploadManualRequired("Identifiants Google OAuth manquants.")
    client_id, client_secret = creds
    async with httpx.AsyncClient(timeout=30) as client:
        res = await client.post(
            YOUTUBE_TOKEN,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if res.status_code >= 400:
            raise UploadManualRequired(
                f"Jeton YouTube expiré ({res.status_code}). Reconnectez le compte."
            )
        data = res.json()
    expires = datetime.now(UTC) + timedelta(seconds=int(data.get("expires_in") or 3600))
    rotated = str(data.get("refresh_token") or "") or None
    return str(data["access_token"]), rotated, expires


async def exchange_tiktok_code(
    settings: Settings, *, code: str, redirect_uri: str
) -> UploadResult:
    creds = _tiktok_creds(settings)
    if creds is None:
        raise UploadManualRequired("Identifiants TikTok OAuth manquants.")
    client_key, client_secret = creds
    async with httpx.AsyncClient(timeout=30) as client:
        res = await client.post(
            TIKTOK_TOKEN,
            data={
                "client_key": client_key,
                "client_secret": client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            },
        )
        if res.status_code >= 400:
            raise UploadManualRequired(f"Échange TikTok échoué ({res.status_code}).")
        tokens = res.json()
        open_id = str(tokens.get("open_id") or "")
        access = str(tokens.get("access_token") or "")
        if not access:
            raise UploadManualRequired("TikTok n'a pas renvoyé de jeton d'accès.")
        display = "TikTok"
        if open_id:
            me = await client.get(
                "https://open.tiktokapis.com/v2/user/info/",
                params={"fields": "display_name,avatar_url"},
                headers={"Authorization": f"Bearer {access}"},
            )
            if me.status_code < 400:
                user = (me.json().get("data") or {}).get("user") or {}
                display = str(user.get("display_name") or display)
    expires = datetime.now(UTC) + timedelta(seconds=int(tokens.get("expires_in") or 86400))
    return UploadResult(
        external_post_id="",
        external_url="",
        access_token=access,
        refresh_token=tokens.get("refresh_token"),
        token_expires_at=expires,
        external_account_id=open_id or f"tiktok-{access[:8]}",
        display_name=display,
    )


def _instagram_code(code: str) -> str:
    """Drop the `#_` fragment Instagram appends to the redirect."""
    cleaned = code.strip()
    if cleaned.endswith("#_"):
        cleaned = cleaned[:-2]
    return cleaned.split("#", 1)[0].strip()


def _instagram_token_body(payload: object) -> dict[str, object]:
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    if isinstance(data, dict) and data.get("access_token"):
        return data
    return payload


async def exchange_instagram_code(
    settings: Settings, *, code: str, redirect_uri: str
) -> UploadResult:
    """Instagram Login: short-lived user token, then a 60-day token for Reels."""
    creds = _meta_creds(settings)
    if creds is None:
        raise UploadManualRequired("Identifiants Instagram OAuth manquants.")
    app_id, app_secret = creds
    async with httpx.AsyncClient(timeout=30) as client:
        short = await client.post(
            INSTAGRAM_TOKEN,
            data={
                "client_id": app_id,
                "client_secret": app_secret,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "code": _instagram_code(code),
            },
        )
        if short.status_code >= 400:
            raise UploadManualRequired(f"Échange Instagram échoué ({short.status_code}).")
        short_body = _instagram_token_body(short.json())
        short_token = str(short_body.get("access_token") or "")
        ig_user_id = str(short_body.get("user_id") or "")
        if not short_token:
            raise UploadManualRequired("Instagram n'a pas renvoyé de jeton d'accès.")
        long = await client.get(
            INSTAGRAM_LONG_LIVED,
            params={
                "grant_type": "ig_exchange_token",
                "client_secret": app_secret,
                "access_token": short_token,
            },
        )
        if long.status_code >= 400:
            raise UploadManualRequired(
                f"Jeton Instagram long terme refusé ({long.status_code})."
            )
        long_body = long.json()
        token = str(long_body.get("access_token") or "")
        if not token:
            raise UploadManualRequired("Instagram n'a pas renvoyé de jeton long terme.")
        expires_in = int(long_body.get("expires_in") or 5184000)
        profile = await client.get(
            f"{INSTAGRAM_GRAPH}/me",
            params={"fields": "user_id,username,name", "access_token": token},
        )
        display = "Instagram"
        if profile.status_code < 400:
            body = profile.json()
            ig_user_id = str(body.get("user_id") or ig_user_id)
            display = str(body.get("username") or body.get("name") or display)
        if not ig_user_id:
            raise UploadManualRequired("Instagram n'a pas renvoyé d'identifiant de compte.")
    return UploadResult(
        external_post_id="",
        external_url="",
        access_token=token,
        refresh_token=str(long_body.get("refresh_token") or "") or None,
        token_expires_at=datetime.now(UTC) + timedelta(seconds=expires_in),
        external_account_id=ig_user_id,
        display_name=display,
    )


def tiktok_token_expired(expires_at: datetime | None, *, now: datetime | None = None) -> bool:
    """True when the access token is missing an expiry or is about to lapse."""
    if expires_at is None:
        return True
    current = now or datetime.now(UTC)
    expiry = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=UTC)
    return expiry <= current + timedelta(minutes=2)


async def refresh_tiktok_token(
    settings: Settings, *, refresh_token: str
) -> tuple[str, str, datetime]:
    """Exchange a refresh token. TikTok rotates it: the previous one is then dead."""
    creds = _tiktok_creds(settings)
    if creds is None:
        raise UploadManualRequired("Identifiants TikTok OAuth manquants.")
    client_key, client_secret = creds
    async with httpx.AsyncClient(timeout=30) as client:
        res = await client.post(
            TIKTOK_TOKEN,
            data={
                "client_key": client_key,
                "client_secret": client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )
    try:
        data = res.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    access = str(data.get("access_token") or "")
    rotated = str(data.get("refresh_token") or "")
    if res.status_code >= 400 or not access or not rotated:
        raise UploadManualRequired("Jeton TikTok expiré. Reconnectez le compte.")
    expires = datetime.now(UTC) + timedelta(seconds=int(data.get("expires_in") or 7200))
    return access, rotated, expires


async def refresh_instagram_token(access_token: str) -> tuple[str, str | None, datetime]:
    """Refresh a long-lived Instagram user token. The new access token replaces the old one."""
    async with httpx.AsyncClient(timeout=30) as client:
        res = await client.get(
            INSTAGRAM_REFRESH,
            params={"grant_type": "ig_refresh_token", "access_token": access_token},
        )
    try:
        data = res.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    access = str(data.get("access_token") or "")
    if res.status_code >= 400 or not access:
        raise UploadManualRequired("Jeton Instagram expiré. Reconnectez le compte.")
    rotated = str(data.get("refresh_token") or "") or None
    expires = datetime.now(UTC) + timedelta(seconds=int(data.get("expires_in") or 5184000))
    return access, rotated, expires


async def upload_clip(
    settings: Settings,
    *,
    platform: SocialPlatform,
    access_token: str,
    refresh_token: str | None,
    external_account_id: str,
    title: str,
    description: str,
    video_bytes: bytes | None = None,
    video_url: str | None = None,
    tiktok: TikTokPost | None = None,
) -> UploadResult:
    if platform is SocialPlatform.YOUTUBE:
        token = access_token
        expires: datetime | None = None
        rotated: str | None = None
        if refresh_token:
            try:
                token, rotated, expires = await refresh_youtube_token(
                    settings, refresh_token=refresh_token
                )
            except UploadManualRequired:
                token = access_token
                rotated = None
        if not video_bytes:
            raise UploadTransientError("Fichier clip manquant pour YouTube.")
        # OAuth alone. An API key from another Google project makes videos.insert
        # return 400 ("API Key and the authentication credential are from different projects").
        result = await _upload_youtube(
            access_token=token,
            title=title,
            description=description,
            video_bytes=video_bytes,
            token_expires_at=expires,
            refreshed_access=token if token != access_token else None,
        )
        if rotated is None:
            return result
        return replace(
            result,
            access_token=token,
            refresh_token=rotated,
            token_expires_at=expires,
        )
    if platform is SocialPlatform.TIKTOK:
        if tiktok is None or not tiktok.video_bytes:
            raise UploadManualRequired(
                "Publication TikTok refusée : le formulaire de consentement est requis."
            )
        token = access_token
        rotated: str | None = None
        refreshed_at: datetime | None = None
        if refresh_token:
            # Caller that still holds the previous refresh token. TikTok invalidates
            # it on this call, so the result carries the replacement for storage.
            token, rotated, refreshed_at = await refresh_tiktok_token(
                settings, refresh_token=refresh_token
            )
        result = await _upload_tiktok(access_token=token, post=tiktok)
        if rotated is None:
            return result
        return replace(
            result,
            access_token=token,
            refresh_token=rotated,
            token_expires_at=refreshed_at,
        )
    if not video_bytes and not video_url:
        raise UploadTransientError("Fichier clip manquant pour Instagram.")
    token = access_token
    ig_rotated: str | None = None
    ig_expires: datetime | None = None
    if refresh_token:
        token, ig_rotated, ig_expires = await refresh_instagram_token(access_token)
    result = await _upload_instagram(
        access_token=token,
        ig_user_id=external_account_id,
        caption=_caption(title, description),
        video_bytes=video_bytes,
        video_url=video_url,
    )
    if token == access_token and ig_rotated is None:
        return result
    return replace(
        result,
        access_token=token,
        refresh_token=ig_rotated,
        token_expires_at=ig_expires,
    )


def _youtube_error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
    except Exception:
        return (response.text or "")[:240]
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return (response.text or "")[:240]
    errors = err.get("errors") or []
    reason = ""
    if errors and isinstance(errors[0], dict):
        reason = str(errors[0].get("reason") or "")
    message = str(err.get("message") or "")
    text = f"{reason}: {message}".strip(": ")
    return text[:300] or (response.text or "")[:240]


def _youtube_privacy_rejected(response: httpx.Response) -> bool:
    """Unverified Google clients cannot upload a public video."""
    detail = _youtube_error_text(response).lower()
    return any(
        token in detail
        for token in (
            "privacy",
            "public",
            "forbidden",
            "uploadlimit",
            "youtube.video.insert",
        )
    )


def _youtube_text(value: str, *, limit: int, fallback: str) -> str:
    """YouTube rejects empty titles and any `<` or `>` in the title or description."""
    cleaned = value.replace("<", "").replace(">", "").replace("\x00", "").strip()
    if not cleaned:
        cleaned = fallback
    encoded = cleaned.encode("utf-8")
    if len(encoded) <= limit:
        return cleaned
    return encoded[:limit].decode("utf-8", errors="ignore").strip() or fallback


async def _upload_youtube(
    *,
    access_token: str,
    title: str,
    description: str,
    video_bytes: bytes,
    token_expires_at: datetime | None,
    refreshed_access: str | None,
) -> UploadResult:
    # Public first. If this Google client is still unverified, YouTube only
    # accepts a private upload — retry that instead of failing the post.
    query = "uploadType=resumable&part=snippet,status"
    safe_title = _youtube_text(title or "", limit=100, fallback="Clip STREAMCLIP")
    safe_description = _youtube_text(description or "", limit=5000, fallback="")
    async with httpx.AsyncClient(timeout=120) as client:
        for privacy in ("public", "private"):
            snippet = {
                "snippet": {
                    "title": safe_title,
                    "description": safe_description,
                    "categoryId": "22",
                },
                "status": {
                    "privacyStatus": privacy,
                    "selfDeclaredMadeForKids": False,
                    "containsSyntheticMedia": False,
                },
            }
            start = await client.post(
                f"{YOUTUBE_UPLOAD}?{query}",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; charset=UTF-8",
                    "X-Upload-Content-Length": str(len(video_bytes)),
                    "X-Upload-Content-Type": "video/mp4",
                },
                content=json.dumps(snippet),
            )
            if (
                start.status_code in (401, 403)
                and privacy == "public"
                and _youtube_privacy_rejected(start)
            ):
                log.warning("youtube_public_rejected", reason=_youtube_error_text(start))
                continue
            detail = _youtube_error_text(start)
            if start.status_code in (401, 403):
                log.warning(
                    "youtube_upload_refused",
                    status=start.status_code,
                    reason=detail,
                )
                raise UploadManualRequired(
                    f"YouTube a refusé l'upload ({start.status_code}). {detail}".strip()[:500]
                )
            if start.status_code >= 400:
                log.warning(
                    "youtube_upload_init_failed",
                    status=start.status_code,
                    reason=detail,
                )
                # A 400 is rejected metadata. Retrying the same body will not succeed.
                if start.status_code == 400:
                    raise UploadManualRequired(
                        f"YouTube a refusé la publication (400). {detail}".strip()[:500]
                    )
                raise UploadTransientError(
                    f"YouTube init échoué ({start.status_code}). {detail}".strip()[:500]
                )
            location = start.headers.get("Location")
            if not location:
                raise UploadTransientError("YouTube n'a pas renvoyé d'URL d'upload.")
            put = await client.put(
                location,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(video_bytes)),
                },
                content=video_bytes,
            )
            if put.status_code not in (200, 201):
                log.warning(
                    "youtube_upload_put_failed",
                    status=put.status_code,
                    reason=_youtube_error_text(put),
                )
                if put.status_code in (401, 403):
                    raise UploadManualRequired(f"YouTube upload refusé ({put.status_code}).")
                raise UploadTransientError(f"YouTube upload échoué ({put.status_code}).")
            body = put.json()
            break
        else:
            raise UploadManualRequired(
                "YouTube a refusé l'upload. Reconnectez le compte."
            )
    video_id = str(body.get("id") or "")
    if not video_id:
        raise UploadTransientError("YouTube n'a pas renvoyé d'identifiant vidéo.")
    return UploadResult(
        external_post_id=video_id,
        external_url=f"https://youtube.com/shorts/{quote(video_id)}",
        access_token=refreshed_access,
        token_expires_at=token_expires_at,
    )


def tiktok_chunk_plan(video_size: int) -> tuple[int, int]:
    """Chunk size and count for Direct Post FILE_UPLOAD."""
    if video_size <= 0:
        raise UploadManualRequired("Fichier TikTok vide.")
    if video_size <= TIKTOK_MAX_SINGLE:
        return video_size, 1
    count = video_size // TIKTOK_CHUNK
    if count < 1:
        return video_size, 1
    return TIKTOK_CHUNK, count


def tiktok_inbox_payload(video_size: int) -> dict[str, object]:
    """Inbox upload. Works for an unaudited app posting to a public account."""
    chunk_size, total = tiktok_chunk_plan(video_size)
    return {
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": video_size,
            "chunk_size": chunk_size,
            "total_chunk_count": total,
        }
    }


def tiktok_init_payload(post: TikTokPost) -> dict[str, object]:
    """Direct Post body. The file is uploaded; TikTok does not pull our domain."""
    chunk_size, total = tiktok_chunk_plan(len(post.video_bytes))
    return {
        "post_info": {
            "title": (post.title or "")[:2200],
            "privacy_level": post.privacy_level,
            "disable_comment": not post.allow_comment,
            "disable_duet": not post.allow_duet,
            "disable_stitch": not post.allow_stitch,
            "brand_organic_toggle": post.brand_organic,
            "brand_content_toggle": post.brand_content,
        },
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": len(post.video_bytes),
            "chunk_size": chunk_size,
            "total_chunk_count": total,
        },
    }


_TIKTOK_ERROR_TEXT = {
    "url_ownership_unverified": "TikTok refuse de récupérer la vidéo depuis ce domaine.",
    "unaudited_client_can_only_post_to_private_accounts": (
        "L'application TikTok n'est pas encore auditée : "
        "seule une publication privée est autorisée."
    ),
    "privacy_level_option_mismatch": "TikTok a refusé cette visibilité pour le compte.",
    "spam_risk_too_many_posts": "TikTok a atteint le plafond de publications pour ce compte.",
    "spam_risk_user_banned_from_posting": (
        "TikTok a bloqué les nouvelles publications de ce compte."
    ),
    "reached_active_user_cap": "TikTok a atteint le quota quotidien de l'application.",
    "scope_not_authorized": (
        "TikTok n'a pas accordé le droit de publication. Reconnectez le compte."
    ),
    "access_token_invalid": "Le jeton TikTok a expiré. Reconnectez le compte.",
}


def _tiktok_error_code(body: dict[str, object]) -> tuple[str, str]:
    error = body.get("error")
    if not isinstance(error, dict):
        return "", ""
    return str(error.get("code") or ""), str(error.get("message") or "")


def tiktok_failure_message(response: httpx.Response) -> str:
    """Human-readable TikTok error, including the provider code."""
    try:
        body = response.json()
    except Exception:
        body = {}
    code, message = _tiktok_error_code(body if isinstance(body, dict) else {})
    if code and code != "ok":
        text = _TIKTOK_ERROR_TEXT.get(code) or message or "TikTok a refusé la publication."
        return f"{text} ({code})"[:1000]
    snippet = (response.text or "").strip().replace("\n", " ")[:180]
    if snippet:
        return f"TikTok a refusé la publication ({response.status_code}): {snippet}"[:1000]
    return f"TikTok a refusé la publication ({response.status_code})."


async def query_tiktok_creator(access_token: str) -> TikTokCreatorInfo:
    """Latest creator_info. A non-ok code means the user cannot post right now."""
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            TIKTOK_CREATOR,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            json={},
        )
    if response.status_code in (401, 403):
        return TikTokCreatorInfo(
            nickname="",
            username="",
            avatar_url="",
            privacy_level_options=[],
            comment_disabled=True,
            duet_disabled=True,
            stitch_disabled=True,
            max_video_post_duration_sec=0,
            can_post=False,
            block_reason="TikTok a refusé l'accès. Reconnectez le compte, puis réessayez.",
        )
    try:
        body = response.json()
    except Exception as exc:
        raise UploadTransientError("Réponse TikTok illisible.") from exc
    code, message = _tiktok_error_code(body if isinstance(body, dict) else {})
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        data = {}
    options = [str(item) for item in (data.get("privacy_level_options") or []) if str(item)]
    blocked = response.status_code >= 400 or (code and code != "ok") or not options
    reason = None
    if blocked:
        reason = (
            "TikTok n'accepte plus de publication sur ce compte pour le moment. "
            "Réessayez plus tard."
            if code in {"spam_risk_too_many_posts", "reached_active_user_cap"}
            else (message or "TikTok n'autorise pas la publication pour le moment.")
        )
    return TikTokCreatorInfo(
        nickname=str(data.get("creator_nickname") or ""),
        username=str(data.get("creator_username") or ""),
        avatar_url=str(data.get("creator_avatar_url") or ""),
        privacy_level_options=options,
        comment_disabled=bool(data.get("comment_disabled")),
        duet_disabled=bool(data.get("duet_disabled")),
        stitch_disabled=bool(data.get("stitch_disabled")),
        max_video_post_duration_sec=int(data.get("max_video_post_duration_sec") or 0),
        can_post=not blocked,
        block_reason=reason,
    )


async def fetch_tiktok_status(
    access_token: str, publish_id: str
) -> tuple[str, str | None, str | None]:
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            TIKTOK_STATUS,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            json={"publish_id": publish_id},
        )
    if response.status_code in (401, 403):
        raise UploadManualRequired(
            "TikTok a refusé le suivi de publication. Reconnectez le compte."
        )
    if response.status_code >= 400:
        raise UploadTransientError(f"Statut TikTok indisponible ({response.status_code}).")
    body = response.json()
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise UploadTransientError("Statut TikTok illisible.")
    status = str(data.get("status") or "")
    ids = data.get("publicaly_available_post_id") or data.get("publicly_available_post_id") or []
    post_id = str(ids[0]) if isinstance(ids, list) and ids else None
    reason = str(data.get("fail_reason") or "") or None
    return status, post_id, reason


async def _put_tiktok_file(
    client: httpx.AsyncClient, *, upload_url: str, video: bytes
) -> None:
    chunk_size, total = tiktok_chunk_plan(len(video))
    offset = 0
    for index in range(total):
        end = len(video) if index == total - 1 else offset + chunk_size
        chunk = video[offset:end]
        last = end - 1
        response = await client.put(
            upload_url,
            content=chunk,
            headers={
                "Content-Type": "video/mp4",
                "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {offset}-{last}/{len(video)}",
            },
        )
        # 206 while chunks remain, 201 when the file is complete.
        expected = {201, 200} if index == total - 1 else {206, 201, 200}
        if response.status_code not in expected:
            raise UploadManualRequired(tiktok_failure_message(response))
        offset = end


def _tiktok_rejected(code: str, message: str) -> str:
    text = _TIKTOK_ERROR_TEXT.get(code) or message or "TikTok a refusé la publication."
    return f"{text} ({code})"[:1000] if code else text[:1000]


async def _tiktok_init(
    client: httpx.AsyncClient, url: str, access_token: str, body: dict[str, object]
) -> tuple[str, dict[str, object]]:
    response = await client.post(
        url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        json=body,
    )
    try:
        payload = response.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    code, _message = _tiktok_error_code(payload)
    if response.status_code >= 400 or (code and code != "ok"):
        if not code:
            raise UploadManualRequired(tiktok_failure_message(response))
        return code, payload
    return "ok", payload


async def _upload_tiktok(*, access_token: str, post: TikTokPost) -> UploadResult:
    """Direct Post, then a private retry, then the inbox when the app is unaudited.

    TikTok blocks /video/init/ for an unaudited client whose account is public,
    even when privacy_level is SELF_ONLY. The inbox endpoint still accepts the file.
    """
    inbox = False
    async with httpx.AsyncClient(timeout=120) as client:
        code, payload = await _tiktok_init(
            client, TIKTOK_INIT, access_token, tiktok_init_payload(post)
        )
        if (
            code == "unaudited_client_can_only_post_to_private_accounts"
            and post.privacy_level != "SELF_ONLY"
        ):
            post = replace(post, privacy_level="SELF_ONLY")
            code, payload = await _tiktok_init(
                client, TIKTOK_INIT, access_token, tiktok_init_payload(post)
            )
        if code == "unaudited_client_can_only_post_to_private_accounts":
            inbox = True
            log.info("tiktok_direct_post_unaudited", fallback="inbox")
            code, payload = await _tiktok_init(
                client, TIKTOK_INBOX, access_token, tiktok_inbox_payload(len(post.video_bytes))
            )
        if code != "ok":
            message = ""
            error = payload.get("error")
            if isinstance(error, dict):
                message = str(error.get("message") or "")
            raise UploadManualRequired(_tiktok_rejected(code, message))
        raw_data = payload.get("data")
        data = raw_data if isinstance(raw_data, dict) else {}
        publish_id = str(data.get("publish_id") or "")
        upload_url = str(data.get("upload_url") or "")
        if not publish_id or not upload_url:
            raise UploadManualRequired("TikTok n'a pas fourni d'URL d'envoi.")
        await _put_tiktok_file(client, upload_url=upload_url, video=post.video_bytes)
        if inbox:
            return UploadResult(
                external_post_id=publish_id,
                external_url="https://www.tiktok.com/",
                inbox=True,
            )
        try:
            status, post_id, reason = await fetch_tiktok_status(access_token, publish_id)
        except UploadTransientError:
            # Do not retry the init: TikTok already accepted the file.
            status, post_id, reason = "PROCESSING_UPLOAD", None, None
    if status == "FAILED":
        raise UploadManualRequired(reason or "TikTok a refusé la publication.")
    if status == "SEND_TO_USER_INBOX":
        return UploadResult(
            external_post_id=publish_id,
            external_url="https://www.tiktok.com/",
            inbox=True,
        )
    username = post.creator_username.strip().lstrip("@")
    url = (
        f"https://www.tiktok.com/@{quote(username)}/video/{quote(post_id)}"
        if username and post_id
        else "https://www.tiktok.com/"
    )
    return UploadResult(
        external_post_id=publish_id,
        external_url=url,
        pending=status != "PUBLISH_COMPLETE",
    )


def _meta_error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
    except Exception:
        return (response.text or "")[:240]
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return (response.text or "")[:240]
    message = str(err.get("message") or "")
    code = err.get("code")
    detail = f"{message} ({code})" if code else message
    return detail[:300] or (response.text or "")[:240]


async def _upload_instagram(
    *,
    access_token: str,
    ig_user_id: str,
    caption: str,
    video_bytes: bytes | None = None,
    video_url: str | None = None,
) -> UploadResult:
    """Publish a Reel on graph.instagram.com. Bytes upload so Instagram does not fetch S3."""
    async with httpx.AsyncClient(timeout=180) as client:
        form: dict[str, str] = {
            "media_type": "REELS",
            "caption": caption[:2200],
            "share_to_feed": "true",
            "access_token": access_token,
        }
        if video_bytes:
            form["upload_type"] = "resumable"
        elif video_url:
            form["video_url"] = video_url
        else:
            raise UploadTransientError("Fichier clip manquant pour Instagram.")
        create = await client.post(f"{INSTAGRAM_GRAPH}/{ig_user_id}/media", data=form)
        if create.status_code in (401, 403):
            raise UploadManualRequired(
                f"Instagram a refusé la création ({create.status_code}). "
                f"{_meta_error_text(create)} Reconnectez le compte.".strip()[:1000]
            )
        if create.status_code >= 400:
            raise UploadManualRequired(
                f"Publication Instagram indisponible ({create.status_code}). "
                f"{_meta_error_text(create)} "
                "Vérifiez que le compte Instagram est un compte professionnel.".strip()[:1000]
            )
        created = create.json()
        creation_id = str(created.get("id") or "")
        if not creation_id:
            raise UploadTransientError("Instagram n'a pas renvoyé de container id.")
        if video_bytes:
            uri = str(
                created.get("uri")
                or f"https://rupload.facebook.com/ig-api-upload/{META_GRAPH_VERSION}/{creation_id}"
            )
            uploaded = await client.post(
                uri,
                content=video_bytes,
                headers={
                    "Authorization": f"OAuth {access_token}",
                    "offset": "0",
                    "file_size": str(len(video_bytes)),
                    "Content-Type": "application/octet-stream",
                },
            )
            ok = False
            try:
                ok = bool(uploaded.json().get("success"))
            except Exception:
                ok = False
            if uploaded.status_code >= 400 or not ok:
                raise UploadManualRequired(
                    f"Envoi Instagram échoué ({uploaded.status_code}). "
                    f"{_meta_error_text(uploaded)}".strip()[:1000]
                )
        # Poll container until finished (Meta asks callers to wait before publish).
        for _ in range(20):
            status = await client.get(
                f"{INSTAGRAM_GRAPH}/{creation_id}",
                params={"fields": "status_code", "access_token": access_token},
            )
            body = status.json() if status.status_code < 400 else {}
            code = str(body.get("status_code") or "")
            if code == "FINISHED":
                break
            if code in {"ERROR", "EXPIRED"}:
                raise UploadManualRequired(
                    f"Container Instagram en erreur ({code}). {_meta_error_text(status)}".strip()[
                        :1000
                    ]
                )
            await _sleep(3)
        else:
            raise UploadTransientError("Container Instagram toujours en traitement.")
        publish = await client.post(
            f"{INSTAGRAM_GRAPH}/{ig_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": access_token},
        )
        if publish.status_code >= 400:
            raise UploadManualRequired(
                f"Publication Instagram échouée ({publish.status_code}). "
                f"{_meta_error_text(publish)}".strip()[:1000]
            )
        media_id = str(publish.json().get("id") or creation_id)
        permalink = await client.get(
            f"{INSTAGRAM_GRAPH}/{media_id}",
            params={"fields": "permalink", "access_token": access_token},
        )
        link = ""
        if permalink.status_code < 400:
            link = str(permalink.json().get("permalink") or "")
    return UploadResult(
        external_post_id=media_id,
        external_url=link or f"https://www.instagram.com/reel/{quote(media_id)}/",
    )


def _caption(title: str, description: str) -> str:
    parts = [p for p in (title.strip(), description.strip()) if p]
    return "\n\n".join(parts)[:2200]


def _google_creds(settings: Settings) -> tuple[str, str] | None:
    cid = (settings.social_google_client_id or "").strip()
    secret = (
        settings.social_google_client_secret.get_secret_value()
        if settings.social_google_client_secret
        else ""
    )
    return (cid, secret) if cid and secret else None


def _tiktok_creds(settings: Settings) -> tuple[str, str] | None:
    cid = (settings.social_tiktok_client_key or "").strip()
    secret = (
        settings.social_tiktok_client_secret.get_secret_value()
        if settings.social_tiktok_client_secret
        else ""
    )
    return (cid, secret) if cid and secret else None


def _meta_creds(settings: Settings) -> tuple[str, str] | None:
    cid = (settings.social_meta_app_id or "").strip()
    secret = (
        settings.social_meta_app_secret.get_secret_value()
        if settings.social_meta_app_secret
        else ""
    )
    return (cid, secret) if cid and secret else None


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)


def platform_needs_bytes(platform: SocialPlatform) -> bool:
    # TikTok and YouTube send the file. Instagram receives a public URL.
    return platform in (SocialPlatform.YOUTUBE, SocialPlatform.TIKTOK)
