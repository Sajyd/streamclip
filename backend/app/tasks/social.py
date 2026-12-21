"""Social uploads and status checks. Once accepted, only poll the remote ID."""

import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import httpx

from app.context import AppContext
from app.models.clips import Clip, ClipVersion, SocialAccount, SocialPublication, StorageAsset
from app.models.enums import (
    AssetStatus,
    ClipVersionStatus,
    PublicationStatus,
    SocialAccountStatus,
    SocialPlatform,
)
from app.services import social, social_upload
from app.tasks.queue import ClaimedTask, PermanentTaskError, enqueue, task_handler


async def _credentials(ctx: AppContext, pub: SocialPublication) -> tuple[str, str]:
    # Serialize refreshes per account, including the ones from the TikTok composer.
    # Commit rotated credentials independently of the subsequent video request.
    async with ctx.db.system_tx() as session:
        account = await session.get(SocialAccount, pub.social_account_id, with_for_update=True)
        if (
            not account
            or account.organization_id != pub.organization_id
            or account.platform != pub.platform
            or account.status != SocialAccountStatus.CONNECTED
        ):
            raise social_upload.UploadManualRequired("Reconnectez le compte dans les paramètres.")
        return await social.account_token(ctx.settings, account), account.external_account_id


async def _record_problem(
    ctx: AppContext,
    pub_id: uuid.UUID,
    message: str,
    status: PublicationStatus,
    *,
    account_error: bool = False,
) -> None:
    async with ctx.db.system_tx() as session:
        pub = await session.get(SocialPublication, pub_id, with_for_update=True)
        if not pub or pub.status not in (PublicationStatus.UPLOADING, PublicationStatus.PROCESSING):
            return
        pub.status = status
        pub.last_error = message[:1000]
        if account_error:
            acc = await session.get(SocialAccount, pub.social_account_id)
            if acc and acc.organization_id == pub.organization_id:
                acc.last_error = pub.last_error


async def _save_result(
    ctx: AppContext, pub_id: uuid.UUID, result: social_upload.UploadResult, *, poll: int = 0
) -> None:
    async with ctx.db.system_tx() as session:
        pub = await session.get(SocialPublication, pub_id, with_for_update=True)
        if not pub or pub.status not in (PublicationStatus.UPLOADING, PublicationStatus.PROCESSING):
            return
        pub.external_post_id = result.external_post_id[:128]
        pub.external_url = result.external_url[:500] or None
        pub.last_error = None
        if result.inbox:
            pub.status = PublicationStatus.MANUAL_REQUIRED
            pub.last_error = "Ouvrez la boîte de réception TikTok pour terminer la publication."
            return
        if result.pending:
            # Poll outside the upload request. The cron worker can be interrupted
            # between checks without re-creating a Reel or uploading another MP4.
            if poll >= 24:
                pub.status = PublicationStatus.MANUAL_REQUIRED
                pub.last_error = "Vidéo envoyée, publication non confirmée. Vérifiez le compte avant tout renvoi."
                return
            pub.status = PublicationStatus.PROCESSING
            delay = min(900, 60 * (2 ** (poll // 3)))
            await enqueue(
                session,
                "social.check_status",
                {"publication_id": str(pub.id), "poll": poll + 1},
                queue="social",
                organization_id=pub.organization_id,
                idempotency_key=f"social-status:{pub.id}:{poll + 1}",
                run_at=datetime.now(UTC) + timedelta(seconds=delay),
            )
            return
        pub.status = PublicationStatus.PUBLISHED
        pub.published_at = datetime.now(UTC)
        acc = await session.get(SocialAccount, pub.social_account_id)
        if acc and acc.organization_id == pub.organization_id:
            acc.last_error = None


async def _send_clip(
    ctx: AppContext, pub: SocialPublication, key: str
) -> social_upload.UploadResult:
    if ctx.storage is None:
        raise social_upload.UploadTransientError("Stockage temporairement indisponible.")
    token, identity = await _credentials(ctx, pub)
    video_bytes = None
    video_url = None
    tiktok_post = None
    if pub.platform == SocialPlatform.TIKTOK:
        options = pub.post_options or {}
        if not options.get("consented") or options.get("auto") or not pub.privacy:
            raise social_upload.UploadManualRequired(
                "Confirmez la visibilité et la publication de ce clip sur TikTok."
            )
        creator = await social_upload.query_tiktok_creator(token)
        if not creator.can_post or pub.privacy not in creator.privacy_level_options:
            raise social_upload.UploadManualRequired(
                creator.block_reason or "Vérifiez la visibilité proposée par TikTok."
            )
        if options.get("creator_username") and options["creator_username"] != creator.username:
            raise social_upload.UploadManualRequired(
                "Le compte TikTok a changé. Confirmez à nouveau la publication."
            )
        tiktok_post = social_upload.TikTokPost(
            title=pub.title,
            privacy_level=pub.privacy,
            allow_comment=bool(options.get("allow_comment")) and not creator.comment_disabled,
            allow_duet=bool(options.get("allow_duet")) and not creator.duet_disabled,
            allow_stitch=bool(options.get("allow_stitch")) and not creator.stitch_disabled,
            brand_organic=bool(options.get("brand_organic")),
            brand_content=bool(options.get("brand_content")),
            video_bytes=b"",
            video_url=social.clip_pull_url(ctx.settings, key),
            creator_username=creator.username,
        )
    elif pub.platform == SocialPlatform.YOUTUBE:
        video_bytes = await ctx.storage.get_object(key)
    else:
        video_url = await ctx.storage.presigned_download_url(key, expires_seconds=3600)
    return await social_upload.upload_clip(
        ctx.settings,
        platform=pub.platform,
        access_token=token,
        refresh_token=None,
        external_account_id=identity,
        title=pub.title,
        description=pub.description,
        video_bytes=video_bytes,
        video_url=video_url,
        tiktok=tiktok_post,
    )


@task_handler("social.publish")
async def publish_social_clip(ctx: AppContext, task: ClaimedTask) -> None:
    pub_id = uuid.UUID(task.payload["publication_id"])
    async with ctx.db.system_tx() as session:
        pub = await session.get(SocialPublication, pub_id, with_for_update=True)
        if pub is None:
            raise PermanentTaskError("publication missing")
        if pub.status == PublicationStatus.UPLOADING and not pub.external_post_id:
            # A previous worker was interrupted before it recorded the outcome.
            pub.status = PublicationStatus.MANUAL_REQUIRED
            pub.last_error = "Envoi interrompu. Vérifiez le compte avant de réessayer."
            return
        if pub.status != PublicationStatus.QUEUED or pub.external_post_id:
            return
        clip = await session.get(Clip, pub.clip_id) if pub.clip_id else None
        version = (
            await session.get(ClipVersion, pub.clip_version_id) if pub.clip_version_id else None
        )
        asset = (
            await session.get(StorageAsset, version.video_asset_id)
            if version and version.video_asset_id
            else None
        )
        if (
            not clip
            or clip.deleted_at
            or clip.organization_id != pub.organization_id
            or not version
            or version.clip_id != clip.id
            or version.status != ClipVersionStatus.READY
            or not asset
            or asset.organization_id != pub.organization_id
            or asset.status != AssetStatus.AVAILABLE
        ):
            pub.status = PublicationStatus.FAILED
            pub.last_error = "Fichier clip introuvable pour la publication."
            return
        pub.attempts += 1
        pub.status = PublicationStatus.UPLOADING
        pub.last_error = None
        key = asset.key
    try:
        result = await _send_clip(ctx, pub, key)
    except social_upload.UploadManualRequired as exc:
        await _record_problem(
            ctx, pub_id, exc.message, PublicationStatus.MANUAL_REQUIRED, account_error=True
        )
        return
    except Exception as exc:
        message = (
            str(exc)
            if isinstance(exc, social_upload.UploadTransientError)
            else "Envoi temporairement indisponible."
        )
        status = (
            PublicationStatus.QUEUED
            if task.attempts < task.max_attempts
            else PublicationStatus.FAILED
        )
        await _record_problem(ctx, pub_id, message, status)
        raise social_upload.UploadTransientError(message) from None
    await _save_result(ctx, pub_id, result)


async def _check_remote(ctx: AppContext, pub: SocialPublication) -> social_upload.UploadResult:
    token, identity = await _credentials(ctx, pub)
    remote_id = pub.external_post_id
    if not remote_id:
        raise social_upload.UploadManualRequired("Identifiant de publication manquant.")
    if pub.platform == SocialPlatform.INSTAGRAM:
        return await social_upload.finish_instagram_reel(token, remote_id, identity)

    url = pub.external_url or ""
    if pub.platform == SocialPlatform.YOUTUBE:
        status, _, reason = await social_upload.fetch_youtube_status(token, remote_id)
        complete = status == "PUBLISH_COMPLETE"
    else:
        status, post_id, reason = await social_upload.fetch_tiktok_status(token, remote_id)
        complete = social_upload.tiktok_post_complete(status, post_id, pub.privacy or "")
        if reason:
            reason = social_upload.tiktok_failure_reason(reason)
        username = str((pub.post_options or {}).get("creator_username") or "").strip().lstrip("@")
        if complete and username and post_id:
            url = f"https://www.tiktok.com/@{quote(username)}/video/{quote(post_id)}"
    if status == "MANUAL_REQUIRED":
        raise social_upload.UploadManualRequired(reason or "Vérifiez la publication.")
    if status == "FAILED":
        await _record_problem(
            ctx, pub.id, reason or "Publication refusée.", PublicationStatus.FAILED
        )
        raise PermanentTaskError("provider rejected video")
    return social_upload.UploadResult(
        external_post_id=remote_id,
        external_url=url,
        pending=not complete,
        inbox=status == "SEND_TO_USER_INBOX",
    )


@task_handler("social.tiktok_status")  # Legacy jobs already in the queue.
@task_handler("social.check_status")
async def poll_social_publish(ctx: AppContext, task: ClaimedTask) -> None:
    pub_id = uuid.UUID(task.payload["publication_id"])
    async with ctx.db.system_tx() as session:
        pub = await session.get(SocialPublication, pub_id)
        if not pub or pub.status != PublicationStatus.PROCESSING:
            return
    try:
        result = await _check_remote(ctx, pub)
    except social_upload.UploadManualRequired as exc:
        await _record_problem(ctx, pub_id, exc.message, PublicationStatus.MANUAL_REQUIRED)
        return
    except (httpx.HTTPError, social_upload.UploadTransientError, ValueError):
        if task.attempts >= task.max_attempts:
            await _record_problem(
                ctx,
                pub_id,
                "Suivi indisponible. Vérifiez la publication sur le réseau.",
                PublicationStatus.MANUAL_REQUIRED,
            )
        raise social_upload.UploadTransientError("Suivi temporairement indisponible.") from None
    await _save_result(ctx, pub_id, result, poll=int(task.payload.get("poll", 1)))


@task_handler("social.refresh_instagram")
async def renew_instagram(ctx: AppContext, task: ClaimedTask) -> None:
    """Long-lived tokens must be refreshed before expiry, even between broadcasts."""
    async with ctx.db.system_tx() as session:
        acc = await session.get(
            SocialAccount, uuid.UUID(task.payload["account_id"]), with_for_update=True
        )
        if (
            not acc
            or acc.platform != SocialPlatform.INSTAGRAM
            or acc.status != SocialAccountStatus.CONNECTED
        ):
            return
        try:
            await social.account_token(ctx.settings, acc)
        except social_upload.UploadManualRequired as exc:
            acc.last_error = exc.message[:1000]
