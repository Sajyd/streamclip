"""Upload a rendered clip to YouTube / TikTok / Instagram."""

from __future__ import annotations

import json
from dataclasses import dataclass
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
META_TOKEN = "https://graph.facebook.com/v21.0/oauth/access_token"
META_GRAPH = "https://graph.facebook.com/v21.0"


@dataclass(frozen=True)
class UploadResult:
    external_post_id: str
    external_url: str
    access_token: str | None = None
    refresh_token: str | None = None
    token_expires_at: datetime | None = None
    external_account_id: str | None = None
    display_name: str | None = None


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
) -> tuple[str, datetime | None]:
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
    return str(data["access_token"]), expires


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


async def exchange_meta_code(
    settings: Settings, *, code: str, redirect_uri: str
) -> UploadResult:
    creds = _meta_creds(settings)
    if creds is None:
        raise UploadManualRequired("Identifiants Meta OAuth manquants.")
    app_id, app_secret = creds
    async with httpx.AsyncClient(timeout=30) as client:
        short = await client.get(
            META_TOKEN,
            params={
                "client_id": app_id,
                "client_secret": app_secret,
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )
        if short.status_code >= 400:
            raise UploadManualRequired(f"Échange Meta échoué ({short.status_code}).")
        short_token = str(short.json().get("access_token") or "")
        long = await client.get(
            META_TOKEN,
            params={
                "grant_type": "fb_exchange_token",
                "client_id": app_id,
                "client_secret": app_secret,
                "fb_exchange_token": short_token,
            },
        )
        token = (
            str(long.json().get("access_token") or short_token)
            if long.status_code < 400
            else short_token
        )
        expires_in = int((long.json() if long.status_code < 400 else {}).get("expires_in") or 5184000)
        me = await client.get(
            f"{META_GRAPH}/me/accounts",
            params={"fields": "id,name,access_token,instagram_business_account", "access_token": token},
        )
        if me.status_code >= 400:
            raise UploadManualRequired(
                "Impossible de lister les pages Meta. Vérifiez les permissions Instagram."
            )
        pages = me.json().get("data") or []
        ig_id = None
        page_token = token
        display = "Instagram"
        for page in pages:
            ig = page.get("instagram_business_account") or {}
            if ig.get("id"):
                ig_id = str(ig["id"])
                page_token = str(page.get("access_token") or token)
                display = str(page.get("name") or display)
                break
        if not ig_id:
            raise UploadManualRequired(
                "Aucun compte Instagram professionnel lié à une Page Facebook."
            )
        profile = await client.get(
            f"{META_GRAPH}/{ig_id}",
            params={"fields": "username,name", "access_token": page_token},
        )
        if profile.status_code < 400:
            body = profile.json()
            display = str(body.get("username") or body.get("name") or display)
    return UploadResult(
        external_post_id="",
        external_url="",
        access_token=page_token,
        refresh_token=None,
        token_expires_at=datetime.now(UTC) + timedelta(seconds=expires_in),
        external_account_id=ig_id,
        display_name=display,
    )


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
) -> UploadResult:
    if platform is SocialPlatform.YOUTUBE:
        token = access_token
        expires: datetime | None = None
        if refresh_token:
            try:
                token, expires = await refresh_youtube_token(settings, refresh_token=refresh_token)
            except UploadManualRequired:
                token = access_token
        if not video_bytes:
            raise UploadTransientError("Fichier clip manquant pour YouTube.")
        return await _upload_youtube(
            access_token=token,
            title=title,
            description=description,
            video_bytes=video_bytes,
            token_expires_at=expires,
            refreshed_access=token if token != access_token else None,
        )
    if platform is SocialPlatform.TIKTOK:
        if not video_bytes:
            raise UploadTransientError("Fichier clip manquant pour TikTok.")
        return await _upload_tiktok(
            access_token=access_token,
            title=title,
            video_bytes=video_bytes,
        )
    if not video_url:
        raise UploadTransientError("URL publique manquante pour Instagram.")
    return await _upload_instagram(
        access_token=access_token,
        ig_user_id=external_account_id,
        caption=_caption(title, description),
        video_url=video_url,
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
    snippet = {
        "snippet": {
            "title": (title or "Clip STREAMCLIP")[:100],
            "description": (description or "")[:5000],
            "categoryId": "22",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }
    async with httpx.AsyncClient(timeout=120) as client:
        start = await client.post(
            f"{YOUTUBE_UPLOAD}?uploadType=resumable&part=snippet,status",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(len(video_bytes)),
                "X-Upload-Content-Type": "video/mp4",
            },
            content=json.dumps(snippet),
        )
        if start.status_code in (401, 403):
            raise UploadManualRequired(
                f"YouTube a refusé l'upload ({start.status_code}). Reconnectez le compte."
            )
        if start.status_code >= 400:
            raise UploadTransientError(f"YouTube init échoué ({start.status_code}): {start.text[:200]}")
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
            if put.status_code in (401, 403):
                raise UploadManualRequired(f"YouTube upload refusé ({put.status_code}).")
            raise UploadTransientError(f"YouTube upload échoué ({put.status_code}): {put.text[:200]}")
        body = put.json()
    video_id = str(body.get("id") or "")
    if not video_id:
        raise UploadTransientError("YouTube n'a pas renvoyé d'identifiant vidéo.")
    return UploadResult(
        external_post_id=video_id,
        external_url=f"https://youtube.com/shorts/{quote(video_id)}",
        access_token=refreshed_access,
        token_expires_at=token_expires_at,
    )


async def _upload_tiktok(
    *,
    access_token: str,
    title: str,
    video_bytes: bytes,
) -> UploadResult:
    async with httpx.AsyncClient(timeout=120) as client:
        init = await client.post(
            TIKTOK_INIT,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            json={
                "post_info": {
                    "title": (title or "Clip STREAMCLIP")[:150],
                    "privacy_level": "PUBLIC_TO_EVERYONE",
                    "disable_duet": False,
                    "disable_comment": False,
                    "disable_stitch": False,
                },
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": len(video_bytes),
                    "chunk_size": len(video_bytes),
                    "total_chunk_count": 1,
                },
            },
        )
        if init.status_code in (401, 403):
            raise UploadManualRequired(
                f"TikTok a refusé l'init ({init.status_code}). Reconnectez le compte."
            )
        if init.status_code >= 400:
            # Inbox / unaudited apps often block Direct Post — leave a clear manual path.
            raise UploadManualRequired(
                f"Publication TikTok indisponible ({init.status_code}). "
                "Téléchargez le clip ou finalisez la revue TikTok de l'app."
            )
        data = (init.json().get("data") or {})
        upload_url = str(data.get("upload_url") or "")
        publish_id = str(data.get("publish_id") or "")
        if not upload_url:
            raise UploadManualRequired("TikTok n'a pas fourni d'URL d'upload.")
        put = await client.put(
            upload_url,
            headers={
                "Content-Type": "video/mp4",
                "Content-Length": str(len(video_bytes)),
                "Content-Range": f"bytes 0-{len(video_bytes) - 1}/{len(video_bytes)}",
            },
            content=video_bytes,
        )
        if put.status_code not in (200, 201, 204):
            raise UploadTransientError(f"Upload TikTok échoué ({put.status_code}).")
    return UploadResult(
        external_post_id=publish_id or "tiktok",
        external_url="https://www.tiktok.com/",
    )


async def _upload_instagram(
    *,
    access_token: str,
    ig_user_id: str,
    caption: str,
    video_url: str,
) -> UploadResult:
    async with httpx.AsyncClient(timeout=120) as client:
        create = await client.post(
            f"{META_GRAPH}/{ig_user_id}/media",
            data={
                "media_type": "REELS",
                "video_url": video_url,
                "caption": caption[:2200],
                "share_to_feed": "true",
                "access_token": access_token,
            },
        )
        if create.status_code in (401, 403):
            raise UploadManualRequired(
                f"Instagram a refusé la création ({create.status_code}). Reconnectez le compte."
            )
        if create.status_code >= 400:
            raise UploadManualRequired(
                f"Publication Instagram indisponible ({create.status_code}). "
                "Vérifiez que le compte est un compte pro lié à une Page."
            )
        creation_id = str(create.json().get("id") or "")
        if not creation_id:
            raise UploadTransientError("Instagram n'a pas renvoyé de container id.")
        # Poll container until finished (Meta asks callers to wait before publish).
        for _ in range(20):
            status = await client.get(
                f"{META_GRAPH}/{creation_id}",
                params={"fields": "status_code", "access_token": access_token},
            )
            code = str((status.json() if status.status_code < 400 else {}).get("status_code") or "")
            if code == "FINISHED":
                break
            if code in {"ERROR", "EXPIRED"}:
                raise UploadTransientError(f"Container Instagram en erreur ({code}).")
            await _sleep(3)
        else:
            raise UploadTransientError("Container Instagram toujours en traitement.")
        publish = await client.post(
            f"{META_GRAPH}/{ig_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": access_token},
        )
        if publish.status_code >= 400:
            raise UploadTransientError(
                f"Publication Instagram échouée ({publish.status_code}): {publish.text[:200]}"
            )
        media_id = str(publish.json().get("id") or creation_id)
    return UploadResult(
        external_post_id=media_id,
        external_url=f"https://www.instagram.com/reel/{quote(media_id)}/",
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
    return platform in {SocialPlatform.YOUTUBE, SocialPlatform.TIKTOK}
