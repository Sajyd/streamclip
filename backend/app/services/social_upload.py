"""Upload a rendered clip to YouTube / TikTok / Instagram."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import httpx
import structlog

from app.core.config import Settings
from app.models.enums import SocialPlatform

log = structlog.get_logger(__name__)

YOUTUBE_PERMISSIONS = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
)
YOUTUBE_UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
YOUTUBE_TOKEN = "https://oauth2.googleapis.com/token"
TIKTOK_TOKEN = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_INIT = "https://open.tiktokapis.com/v2/post/publish/video/init/"
TIKTOK_CREATOR = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
TIKTOK_STATUS = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
TIKTOK_PRIVACY_LEVELS = (
    "PUBLIC_TO_EVERYONE",
    "MUTUAL_FOLLOW_FRIENDS",
    "FOLLOWER_OF_CREATOR",
    "SELF_ONLY",
)
META_GRAPH_VERSION = "v27.0"
INSTAGRAM_PERMISSIONS = ("instagram_business_basic", "instagram_business_content_publish")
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
    # Some providers accept the file before confirming publication.
    pending: bool = False
    # Only when TikTok reports SEND_TO_USER_INBOX on an existing upload.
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
    video_url: str = ""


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


def _youtube_data(response: httpx.Response) -> dict[str, object]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


async def _youtube_tokens(
    client: httpx.AsyncClient, settings: Settings, **grant: str
) -> tuple[str, str | None, datetime]:
    creds = youtube_credentials(settings)
    if creds is None:
        raise UploadManualRequired("Identifiants Google OAuth manquants.")
    try:
        res = await client.post(
            YOUTUBE_TOKEN,
            data={"client_id": creds[0], "client_secret": creds[1], **grant},
        )
    except httpx.HTTPError:
        raise UploadTransientError("Google OAuth est temporairement indisponible.") from None
    data = _youtube_data(res)
    error = str(data.get("error") or "")
    if res.status_code == 429 or res.status_code >= 500 or error == "temporarily_unavailable":
        raise UploadTransientError("Google OAuth est temporairement indisponible.")
    if error == "invalid_grant" and grant["grant_type"] == "refresh_token":
        raise UploadManualRequired(
            "Autorisation YouTube expirée ou révoquée. Reconnectez le compte (invalid_grant)."
        )
    client_errors = {"invalid_client", "deleted_client", "unauthorized_client"}
    if error in client_errors or res.status_code == 401:
        code = error if error in client_errors else "401"
        raise UploadManualRequired(
            "Google a refusé les identifiants OAuth de l'application. "
            "L'administrateur doit vérifier le client Google et son secret "
            f"({code})."
        )
    if error or not res.is_success:
        raise UploadManualRequired(
            f"Google a refusé l'autorisation YouTube ({res.status_code}). Reconnectez le compte."
        )
    if "scope" in data and not set(YOUTUBE_PERMISSIONS).issubset(str(data["scope"]).split()):
        raise UploadManualRequired(
            "Reconnectez YouTube en autorisant la publication et la lecture des vidéos."
        )
    access = str(data.get("access_token") or "")
    expires_in = str(data.get("expires_in") or 3600)
    if not access or not expires_in.isdecimal():
        raise UploadTransientError("Réponse Google OAuth incomplète. Réessayez plus tard.")
    expires = datetime.now(UTC) + timedelta(seconds=int(expires_in))
    return access, str(data.get("refresh_token") or "") or None, expires


async def refresh_youtube_token(
    settings: Settings,
    *,
    refresh_token: str,
) -> tuple[str, str | None, datetime]:
    async with httpx.AsyncClient(timeout=15) as client:
        return await _youtube_tokens(
            client, settings, grant_type="refresh_token", refresh_token=refresh_token
        )


async def exchange_youtube_code(
    settings: Settings, *, code: str, redirect_uri: str
) -> UploadResult:
    """Only connect a channel that can be used again after the access token expires."""
    async with httpx.AsyncClient(timeout=15) as client:
        access, refresh, expires = await _youtube_tokens(
            client, settings, grant_type="authorization_code", code=code, redirect_uri=redirect_uri
        )
        if not refresh:
            raise UploadManualRequired(
                "Google n'a pas accordé l'accès hors connexion. Révoquez l'accès de STREAMCLIP "
                "dans votre compte Google puis reconnectez YouTube."
            )
        channel = await _youtube_item(client, "channels", access, part="snippet", mine="true")
    if not channel.get("id"):
        raise UploadManualRequired(
            "Aucune chaîne YouTube associée à ce compte. Créez ou choisissez une chaîne "
            "puis reconnectez YouTube."
        )
    snippet = channel.get("snippet")
    title = snippet.get("title") if isinstance(snippet, dict) else None
    return UploadResult(
        external_post_id="",
        external_url="",
        access_token=access,
        refresh_token=refresh,
        token_expires_at=expires,
        external_account_id=str(channel["id"])[:128],
        display_name=str(title or "YouTube")[:200],
    )


async def _tiktok_tokens(
    settings: Settings, **grant: str
) -> tuple[str, str, datetime, str]:
    creds = _tiktok_creds(settings)
    if creds is None:
        raise UploadManualRequired("Identifiants TikTok OAuth manquants.")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                TIKTOK_TOKEN,
                data={"client_key": creds[0], "client_secret": creds[1], **grant},
            )
    except httpx.HTTPError:
        raise UploadTransientError("La connexion à TikTok a échoué.") from None
    tokens = _tiktok_response(response)
    if "scope" in tokens and "video.publish" not in str(tokens["scope"]).replace(",", " ").split():
        raise UploadManualRequired(tiktok_failure_reason("scope_not_authorized"))
    access = str(tokens.get("access_token") or "")
    refresh = str(tokens.get("refresh_token") or "")
    expires_in = str(tokens.get("expires_in") or 86400)
    if not access or not refresh or not expires_in.isdecimal():
        raise UploadTransientError("Réponse TikTok OAuth incomplète.")
    expires = datetime.now(UTC) + timedelta(seconds=int(expires_in))
    return access, refresh, expires, str(tokens.get("open_id") or "")


async def exchange_tiktok_code(
    settings: Settings, *, code: str, redirect_uri: str
) -> UploadResult:
    access, refresh, expires, open_id = await _tiktok_tokens(
        settings, code=code, grant_type="authorization_code", redirect_uri=redirect_uri
    )
    if not open_id:
        raise UploadManualRequired("TikTok n'a pas renvoyé d'identifiant de compte.")
    display = "TikTok"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            me = await client.get(
                "https://open.tiktokapis.com/v2/user/info/",
                params={"fields": "display_name"},
                headers={"Authorization": f"Bearer {access}"},
            )
        body = me.json() if me.is_success else {}
        data = body.get("data") if isinstance(body, dict) else None
        user = data.get("user") if isinstance(data, dict) else None
        if isinstance(user, dict):
            display = str(user.get("display_name") or display)
    except (httpx.HTTPError, ValueError):
        log.info("tiktok_profile_unavailable")
    return UploadResult(
        external_post_id="",
        external_url="",
        access_token=access,
        refresh_token=refresh,
        token_expires_at=expires,
        external_account_id=open_id,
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


def instagram_credentials(settings: Settings) -> tuple[str, str] | None:
    """Use the Instagram Login pair together, never a mix of Meta and Instagram."""
    app_id = (getattr(settings, "social_instagram_app_id", None) or "").strip()
    secret = getattr(settings, "social_instagram_app_secret", None)
    if not app_id and not secret:
        app_id = (settings.social_meta_app_id or "").strip()
        secret = settings.social_meta_app_secret
    value = secret.get_secret_value().strip() if secret else ""
    return (app_id, value) if app_id and value else None


def _instagram_oauth_error(response: httpx.Response, body: dict[str, object]) -> str:
    """The callback displays this string in the URL, so never echo provider text."""
    error = body.get("error")
    nested = error if isinstance(error, dict) else {}
    detail = str(body.get("error_message") or nested.get("message") or "").lower()
    if "redirect" in detail:
        return "Vérifiez l'URL de redirection dans les paramètres Instagram Login."
    if "secret" in detail or "client_id" in detail or "client id" in detail:
        return "Vérifiez l'identifiant et le secret de l'application Instagram Login."
    if "code" in detail and ("used" in detail or "expired" in detail):
        return "Ce code Instagram est expiré ou déjà utilisé. Relancez la connexion."
    if response.status_code >= 500 or response.status_code == 429:
        return "Instagram est temporairement indisponible. Réessayez plus tard."
    return (
        f"Connexion Instagram refusée ({response.status_code}). "
        "Utilisez un compte professionnel et autorisez la publication de contenu."
    )


def _instagram_oauth_token(response: httpx.Response) -> dict[str, object]:
    try:
        body = _instagram_token_body(response.json())
    except ValueError:
        body = {}
    if not response.is_success or not body.get("access_token"):
        raise UploadManualRequired(_instagram_oauth_error(response, body))
    return body


async def exchange_instagram_code(
    settings: Settings, *, code: str, redirect_uri: str
) -> UploadResult:
    """Instagram Login: short-lived user token, then a 60-day token for Reels."""
    creds = instagram_credentials(settings)
    if creds is None:
        raise UploadManualRequired("Identifiants Instagram OAuth manquants.")
    app_id, app_secret = creds
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            # Instagram documents multipart form data for the one-time code.
            short = await client.post(
                INSTAGRAM_TOKEN,
                files={
                    "client_id": (None, app_id),
                    "client_secret": (None, app_secret),
                    "grant_type": (None, "authorization_code"),
                    "redirect_uri": (None, redirect_uri),
                    "code": (None, _instagram_code(code)),
                },
            )
            short_body = _instagram_oauth_token(short)
            permissions = short_body.get("permissions")
            if isinstance(permissions, str):
                permissions = permissions.replace(",", " ").split()
            if permissions is not None and (
                not isinstance(permissions, list)
                or not all(p in permissions for p in INSTAGRAM_PERMISSIONS)
            ):
                raise UploadManualRequired(
                    "Reconnectez Instagram et autorisez l'accès au profil et la publication."
                )
            long = await client.get(
                INSTAGRAM_LONG_LIVED,
                params={
                    "grant_type": "ig_exchange_token",
                    "client_secret": app_secret,
                    "access_token": str(short_body["access_token"]),
                },
            )
            long_body = _instagram_oauth_token(long)
            token = str(long_body["access_token"])
            expires_in = int(str(long_body.get("expires_in") or 5184000))
            ig_user_id = str(short_body.get("user_id") or "")
            display = "Instagram"
            # The optional display-name lookup must not discard a successful exchange.
            try:
                profile = await client.get(
                    f"{INSTAGRAM_GRAPH}/me",
                    params={"fields": "user_id,username"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                body = profile.json() if profile.is_success else {}
                if isinstance(body, dict):
                    ig_user_id = str(body.get("user_id") or ig_user_id or body.get("id") or "")
                    display = str(body.get("username") or display)
            except (httpx.HTTPError, ValueError):
                log.info("instagram_profile_unavailable")
    except (httpx.HTTPError, ValueError):
        raise UploadManualRequired(
            "Connexion à Instagram interrompue. Relancez la connexion."
        ) from None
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
    access, rotated, expires, _ = await _tiktok_tokens(
        settings, grant_type="refresh_token", refresh_token=refresh_token
    )
    return access, rotated, expires


async def refresh_instagram_token(access_token: str) -> tuple[str, str | None, datetime]:
    """Refresh a long-lived Instagram user token. The new access token replaces the old one."""
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            res = await client.get(
                INSTAGRAM_REFRESH,
                params={"grant_type": "ig_refresh_token", "access_token": access_token},
            )
    except httpx.HTTPError:
        raise UploadTransientError("Renouvellement Instagram indisponible.") from None
    data = _instagram_response(res)
    access = str(data.get("access_token") or "")
    if not access:
        raise UploadTransientError("Instagram n'a pas renvoyé de jeton d'accès.")
    rotated = str(data.get("refresh_token") or "") or None
    expires = datetime.now(UTC) + timedelta(seconds=int(str(data.get("expires_in") or 5184000)))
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
            token, rotated, expires = await refresh_youtube_token(
                settings, refresh_token=refresh_token
            )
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
        if tiktok is None or not (tiktok.video_bytes or tiktok.video_url):
            raise UploadManualRequired(
                "Publication TikTok refusée : le formulaire de consentement est requis."
            )
        token = access_token
        tiktok_rotated: str | None = None
        refreshed_at: datetime | None = None
        if refresh_token:
            # Caller that still holds the previous refresh token. TikTok invalidates
            # it on this call, so the result carries the replacement for storage.
            token, tiktok_rotated, refreshed_at = await refresh_tiktok_token(
                settings, refresh_token=refresh_token
            )
        result = await _upload_tiktok(access_token=token, post=tiktok)
        if tiktok_rotated is None:
            return result
        return replace(
            result,
            access_token=token,
            refresh_token=tiktok_rotated,
            token_expires_at=refreshed_at,
        )
    if not video_url:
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


def _check_youtube_response(response: httpx.Response) -> None:
    if response.is_success:
        return
    error = _youtube_data(response).get("error")
    error = error if isinstance(error, dict) else {}
    errors = error.get("errors") or []
    reason = ""
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        reason = str(errors[0].get("reason") or "")[:80]
    code = response.status_code
    throttled = reason in {"rateLimitExceeded", "userRateLimitExceeded"}
    if code in (408, 429) or code >= 500 or throttled:
        raise UploadTransientError(f"YouTube est temporairement indisponible ({reason or code}).")
    if reason in {"accessNotConfigured", "serviceDisabled"}:
        message = "L'administrateur doit activer YouTube Data API v3 dans le projet Google."
    elif reason == "youtubeSignupRequired":
        message = "Choisissez un compte avec une chaîne YouTube et reconnectez-le."
    elif code == 401 or reason == "insufficientPermissions":
        message = "Reconnectez YouTube et accordez les autorisations de publication et de lecture."
    elif reason in {"quotaExceeded", "dailyLimitExceeded"}:
        message = "Le quota YouTube est épuisé. Réessayez après sa réinitialisation."
    elif reason == "uploadLimitExceeded":
        message = "La chaîne a atteint la limite de vidéos YouTube. Réessayez plus tard."
    elif reason == "forbiddenPrivacySetting":
        message = "YouTube a refusé la visibilité publique. Vérifiez les restrictions de la chaîne."
    else:
        message = str(error.get("message") or "YouTube a refusé la demande.")[:300]
    raise UploadManualRequired(f"{message} ({reason or code})")


async def _youtube_item(
    client: httpx.AsyncClient, resource: str, access_token: str, **params: str
) -> dict[str, object]:
    try:
        response = await client.get(
            f"https://www.googleapis.com/youtube/v3/{resource}",
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
        )
    except httpx.HTTPError:
        raise UploadTransientError("YouTube est temporairement indisponible.") from None
    _check_youtube_response(response)
    items = _youtube_data(response).get("items")
    if isinstance(items, list):
        if not items:
            return {}
        if isinstance(items[0], dict):
            return items[0]
    raise UploadTransientError("Réponse YouTube illisible.")


def _youtube_status(video: dict[str, object]) -> tuple[str, str, str]:
    video_id = str(video.get("id") or "")
    status = video.get("status")
    if isinstance(status, dict):
        upload = status.get("uploadStatus")
        if upload in ("failed", "rejected", "deleted"):
            reason = status.get("rejectionReason") or status.get("failureReason") or upload
            return "FAILED", video_id, f"YouTube n'a pas publié la vidéo ({reason})."
        if upload == "processed":
            privacy = status.get("privacyStatus")
            if privacy == "public":
                return "PUBLISH_COMPLETE", video_id, ""
            if privacy in ("private", "unlisted"):
                label = "privée" if privacy == "private" else "non répertoriée"
                return (
                    "MANUAL_REQUIRED",
                    video_id,
                    f"La vidéo est {label}. Vérifiez sa visibilité dans YouTube Studio.",
                )
    return "PROCESSING", video_id, ""


async def fetch_youtube_status(access_token: str, video_id: str) -> tuple[str, str, str]:
    """An upload ID alone confirms receipt of the file, not publication."""
    async with httpx.AsyncClient(timeout=15) as client:
        video = await _youtube_item(client, "videos", access_token, part="status", id=video_id)
    if video.get("id") != video_id:
        # videos.list can briefly return no items after a successful insert.
        return "PROCESSING", video_id, ""
    return _youtube_status(video)


def _youtube_text(value: str, *, limit: int, fallback: str) -> str:
    """YouTube rejects empty titles and any `<` or `>` in the title or description."""
    cleaned = value.replace("<", "").replace(">", "").replace("\x00", "").strip()
    if not cleaned:
        cleaned = fallback
    encoded = cleaned.encode("utf-8")
    if len(encoded) <= limit:
        return cleaned
    return encoded[:limit].decode("utf-8", errors="ignore").strip() or fallback


async def _put_youtube_file(
    client: httpx.AsyncClient, location: str, access_token: str, video: bytes
) -> dict[str, object]:
    """Recover a lost final response on this session before considering another upload."""
    size = len(video)
    headers = {"Authorization": f"Bearer {access_token}"}
    offset = 0
    for _attempt in range(2):
        upload_headers = {**headers, "Content-Type": "video/mp4"}
        if offset:
            upload_headers["Content-Range"] = f"bytes {offset}-{size - 1}/{size}"
        try:
            response = await client.put(location, headers=upload_headers, content=video[offset:])
        except httpx.HTTPError:
            response = None
        if response is not None and response.status_code != 308 and response.status_code < 500:
            _check_youtube_response(response)
            data = _youtube_data(response)
            if data.get("id"):
                return data

        # An empty PUT with the total size reports the original result or the last byte.
        if response is None or response.status_code != 308:
            try:
                response = await client.put(
                    location,
                    headers={**headers, "Content-Range": f"bytes */{size}"},
                    content=b"",
                    timeout=10,
                )
            except httpx.HTTPError:
                break
        if response.status_code != 308:
            data = _youtube_data(response)
            if response.is_success and data.get("id"):
                return data
            break
        received = response.headers.get("Range", "")
        if not received:
            offset = 0
        elif received.startswith("bytes=0-") and received[8:].isdigit():
            offset = int(received[8:]) + 1
        else:
            break
        if offset >= size:
            break
    raise UploadManualRequired(
        "YouTube n'a pas confirmé le transfert. Vérifiez YouTube Studio avant de réessayer "
        "pour éviter un doublon."
    )


async def _upload_youtube(
    *,
    access_token: str,
    title: str,
    description: str,
    video_bytes: bytes,
    token_expires_at: datetime | None,
    refreshed_access: str | None,
) -> UploadResult:
    metadata = {
        "snippet": {
            "title": _youtube_text(title or "", limit=100, fallback="Clip STREAMCLIP"),
            "description": _youtube_text(description or "", limit=5000, fallback=""),
            "categoryId": "22",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": False,
        },
    }
    async with httpx.AsyncClient(timeout=60) as client:
        try:
            start = await client.post(
                YOUTUBE_UPLOAD,
                params={"uploadType": "resumable", "part": "snippet,status"},
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "X-Upload-Content-Length": str(len(video_bytes)),
                    "X-Upload-Content-Type": "video/mp4",
                },
                json=metadata,
                timeout=15,
            )
        except httpx.HTTPError:
            raise UploadTransientError("La connexion à YouTube a échoué.") from None
        _check_youtube_response(start)
        location = start.headers.get("Location")
        if not location:
            raise UploadTransientError("YouTube n'a pas renvoyé d'URL d'upload.")
        body = await _put_youtube_file(client, location, access_token, video_bytes)
    state, video_id, _reason = _youtube_status(body)
    return UploadResult(
        external_post_id=video_id,
        external_url=f"https://youtube.com/shorts/{quote(video_id)}",
        access_token=refreshed_access,
        token_expires_at=token_expires_at,
        pending=state != "PUBLISH_COMPLETE",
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


def tiktok_init_payload(post: TikTokPost) -> dict[str, object]:
    """Use a verified HTTPS URL for hosted media, or FILE_UPLOAD for local bytes."""
    source: dict[str, object]
    if post.video_url:
        if not post.video_url.startswith("https://"):
            raise UploadManualRequired("TikTok exige une URL HTTPS sur un domaine vérifié.")
        source = {"source": "PULL_FROM_URL", "video_url": post.video_url}
    else:
        chunk_size, total = tiktok_chunk_plan(len(post.video_bytes))
        source = {
            "source": "FILE_UPLOAD",
            "video_size": len(post.video_bytes),
            "chunk_size": chunk_size,
            "total_chunk_count": total,
        }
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
        "source_info": source,
    }


_TIKTOK_ERROR_TEXT = {
    "url_ownership_unverified": (
        "L'administrateur doit faire vérifier le domaine vidéo de STREAMCLIP par TikTok."
    ),
    "unaudited_client_can_only_post_to_private_accounts": (
        "TikTok exige que STREAMCLIP fasse approuver Direct Post pour les comptes publics. "
        "En attendant, téléchargez le clip et publiez-le dans TikTok."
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
    "invalid_grant": "L'autorisation TikTok a expiré. Reconnectez le compte.",
    "invalid_client": "L'administrateur doit vérifier les identifiants TikTok de STREAMCLIP.",
    "auth_removed": "L'autorisation TikTok a été révoquée. Reconnectez le compte.",
    "video_pull_failed": "TikTok n'a pas pu télécharger la vidéo depuis STREAMCLIP.",
    "internal": "TikTok n'a pas pu traiter la vidéo. Réessayez plus tard.",
}


def tiktok_failure_reason(code: str) -> str:
    """Only return a known description and provider code, never a signed URL or token."""
    if not code or not code.replace("_", "").isalnum() or len(code) > 100:
        return "TikTok a refusé la publication."
    text = _TIKTOK_ERROR_TEXT.get(code, "TikTok a refusé la publication.")
    return f"{text} ({code})"


def _tiktok_response(response: httpx.Response) -> dict[str, object]:
    """TikTok may send errors inside a successful HTTP response."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    error = body.get("error") if isinstance(body, dict) else None
    code = str(error.get("code") or "") if isinstance(error, dict) else str(error or "")
    if (
        response.status_code in (408, 429)
        or response.status_code >= 500
        or code in {"internal_error", "rate_limit_exceeded", "server_error"}
    ):
        raise UploadTransientError(f"TikTok temporairement indisponible ({response.status_code}).")
    if code and code != "ok":
        raise UploadManualRequired(tiktok_failure_reason(code))
    if not response.is_success:
        raise UploadManualRequired(f"TikTok a refusé la publication ({response.status_code}).")
    if not isinstance(body, dict) or not body:
        raise UploadTransientError("Réponse TikTok illisible.")
    return body


async def _tiktok_post(
    url: str, access_token: str, payload: dict[str, object]
) -> dict[str, object]:
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; charset=UTF-8",
                },
                json=payload,
            )
    except httpx.HTTPError:
        raise UploadTransientError("La connexion à TikTok a échoué.") from None
    data = _tiktok_response(response).get("data")
    if not isinstance(data, dict):
        raise UploadTransientError("Réponse TikTok incomplète.")
    return data


async def query_tiktok_creator(access_token: str) -> TikTokCreatorInfo:
    """Latest creator_info. Never turn a refusal into a different privacy selection."""
    reason = None
    try:
        data = await _tiktok_post(TIKTOK_CREATOR, access_token, {})
    except UploadManualRequired as exc:
        data = {}
        reason = exc.message
    raw_options = data.get("privacy_level_options")
    options = (
        [str(item) for item in raw_options if item in TIKTOK_PRIVACY_LEVELS]
        if isinstance(raw_options, list)
        else []
    )
    if not options and not reason:
        reason = "TikTok n'autorise pas la publication sur ce compte pour le moment."
    duration = str(data.get("max_video_post_duration_sec") or 0)
    return TikTokCreatorInfo(
        nickname=str(data.get("creator_nickname") or ""),
        username=str(data.get("creator_username") or ""),
        avatar_url=str(data.get("creator_avatar_url") or ""),
        privacy_level_options=options,
        comment_disabled=bool(data.get("comment_disabled")),
        duet_disabled=bool(data.get("duet_disabled")),
        stitch_disabled=bool(data.get("stitch_disabled")),
        max_video_post_duration_sec=int(duration) if duration.isdecimal() else 0,
        can_post=bool(options),
        block_reason=reason,
    )


async def fetch_tiktok_status(
    access_token: str, publish_id: str
) -> tuple[str, str | None, str | None]:
    data = await _tiktok_post(TIKTOK_STATUS, access_token, {"publish_id": publish_id})
    status = str(data.get("status") or "")
    if not status:
        raise UploadTransientError("Statut TikTok illisible.")
    # TikTok's documented spelling is "publicaly".
    ids = data.get("publicaly_available_post_id") or data.get("publicly_available_post_id")
    post_id = str(ids[0]) if isinstance(ids, list) and ids and ids[0] else None
    reason = str(data.get("fail_reason") or "") or None
    return status, post_id, reason


def tiktok_post_complete(status: str, post_id: str | None, privacy_level: str) -> bool:
    """TikTok can report completion before a public video clears moderation."""
    return status == "PUBLISH_COMPLETE" and (privacy_level != "PUBLIC_TO_EVERYONE" or bool(post_id))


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
            _tiktok_response(response)
            raise UploadManualRequired("Envoi du fichier TikTok refusé.")
        offset = end


async def _upload_tiktok(*, access_token: str, post: TikTokPost) -> UploadResult:
    """Submit exactly one Direct Post with the creator's selected privacy level."""
    data = await _tiktok_post(TIKTOK_INIT, access_token, tiktok_init_payload(post))
    publish_id = str(data.get("publish_id") or "")
    if not publish_id:
        raise UploadManualRequired("TikTok n'a pas fourni d'identifiant de publication.")
    pending = UploadResult(external_post_id=publish_id, external_url="", pending=True)
    if post.video_url:
        # The provider is now fetching the clip. Save the ID before any polling.
        return pending

    upload_url = str(data.get("upload_url") or "")
    if not upload_url:
        raise UploadManualRequired("TikTok n'a pas fourni d'URL d'envoi.")
    async with httpx.AsyncClient(timeout=120) as client:
        await _put_tiktok_file(client, upload_url=upload_url, video=post.video_bytes)
    try:
        status, post_id, _reason = await fetch_tiktok_status(access_token, publish_id)
    except (UploadManualRequired, UploadTransientError):
        # Never repeat init after acceptance. The worker checks the same ID later.
        return pending
    if status == "SEND_TO_USER_INBOX":
        return UploadResult(external_post_id=publish_id, external_url="", inbox=True)
    if not tiktok_post_complete(status, post_id, post.privacy_level):
        return pending
    username = post.creator_username.strip().lstrip("@")
    url = (
        f"https://www.tiktok.com/@{quote(username)}/video/{quote(post_id)}"
        if username and post_id
        else ""
    )
    return UploadResult(external_post_id=publish_id, external_url=url)


def _instagram_response(response: httpx.Response) -> dict[str, object]:
    """Separate retryable Graph errors from permission and media errors.

    Never send the raw provider message to the UI. It may include a signed media URL.
    """
    try:
        body = response.json()
    except ValueError:
        body = None
    error = body.get("error") if isinstance(body, dict) else None
    if response.is_success and not error:
        if not isinstance(body, dict):
            raise UploadTransientError("Réponse Instagram illisible.")
        return body
    detail = error if isinstance(error, dict) else {}
    code = str(detail.get("code") or response.status_code)
    if (
        response.status_code >= 500
        or response.status_code in (408, 429)
        or detail.get("is_transient")
        or code in {"1", "2", "4", "17", "32", "613", "80002"}
        or str(detail.get("error_subcode")) == "2207027"  # Media not yet ready
    ):
        raise UploadTransientError(f"Instagram temporairement indisponible ({code}).")
    if response.status_code in (401, 403) or code in {"10", "102", "190", "200"}:
        raise UploadManualRequired(
            f"Accès Instagram refusé ({code}). Reconnectez votre compte professionnel "
            "et autorisez la publication."
        )
    raise UploadManualRequired(
        f"Instagram a refusé le Reel ({code}). Vérifiez le format de la vidéo "
        "et les autorisations de publication."
    )


async def _upload_instagram(
    *,
    access_token: str,
    ig_user_id: str,
    caption: str,
    video_url: str,
) -> UploadResult:
    """Instagram Login pulls the file. Resumable upload requires Facebook Login."""
    async with httpx.AsyncClient(timeout=20) as client:
        create = await client.post(
            f"{INSTAGRAM_GRAPH}/{ig_user_id}/media",
            headers={"Authorization": f"Bearer {access_token}"},
            json={
                "media_type": "REELS",
                "video_url": video_url,
                "caption": caption[:2200],
                "share_to_feed": True,
            },
        )
    creation_id = str(_instagram_response(create).get("id") or "")
    if not creation_id:
        raise UploadTransientError("Instagram n'a pas renvoyé d'identifiant de conteneur.")
    return UploadResult(external_post_id=creation_id, external_url="", pending=True)


async def finish_instagram_reel(
    access_token: str, creation_id: str, ig_user_id: str
) -> UploadResult:
    """Resume the same container in each worker invocation, even after a timeout."""
    headers = {"Authorization": f"Bearer {access_token}"}
    async with httpx.AsyncClient(timeout=15) as client:
        status = await client.get(
            f"{INSTAGRAM_GRAPH}/{creation_id}",
            params={"fields": "status_code"},
            headers=headers,
        )
        code = _instagram_response(status).get("status_code")
        if code == "PUBLISHED":
            # A previous media_publish may have succeeded before a timeout.
            return UploadResult(external_post_id=creation_id, external_url="")
        if code == "IN_PROGRESS":
            return UploadResult(external_post_id=creation_id, external_url="", pending=True)
        if code in ("ERROR", "EXPIRED"):
            raise UploadManualRequired(
                f"Instagram n'a pas pu traiter le Reel ({code}). "
                "Vérifiez la vidéo puis relancez la publication."
            )
        if code != "FINISHED":
            raise UploadTransientError("Statut du Reel Instagram inconnu.")
        publish = await client.post(
            f"{INSTAGRAM_GRAPH}/{ig_user_id}/media_publish",
            headers=headers,
            json={"creation_id": creation_id},
        )
        media_id = str(_instagram_response(publish).get("id") or "")
        if not media_id:
            # Check the same container on the next tick to resolve ambiguous success.
            return UploadResult(external_post_id=creation_id, external_url="", pending=True)
        link = ""
        try:
            permalink = await client.get(
                f"{INSTAGRAM_GRAPH}/{media_id}",
                params={"fields": "permalink"},
                headers=headers,
                timeout=5,
            )
            body = permalink.json() if permalink.is_success else {}
            if isinstance(body, dict):
                link = str(body.get("permalink") or "")
        except (httpx.HTTPError, ValueError):
            # The post is already live. A media ID is not an Instagram shortcode.
            log.info("instagram_permalink_unavailable")
    return UploadResult(external_post_id=media_id, external_url=link)


def _caption(title: str, description: str) -> str:
    parts = [p for p in (title.strip(), description.strip()) if p]
    return "\n\n".join(parts)[:2200]


def youtube_credentials(settings: Settings) -> tuple[str, str] | None:
    cid = (settings.social_google_client_id or "").strip()
    secret = (
        settings.social_google_client_secret.get_secret_value().strip()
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


def platform_needs_bytes(platform: SocialPlatform) -> bool:
    # Legacy FILE_UPLOAD clients still need bytes. Hosted clips use TikTok URL pull.
    return platform in (SocialPlatform.YOUTUBE, SocialPlatform.TIKTOK)
