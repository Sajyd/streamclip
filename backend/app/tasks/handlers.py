"""Task handlers. Importing this module registers them on the queue.

Handlers are idempotent: the queue guarantees at-least-once execution.
"""

import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import structlog
from sqlalchemy import delete, or_, select, update

from app.context import AppContext
from app.email import templates
from app.models.analysis import HighlightCandidate
from app.models.billing import Plan, Subscription
from app.models.clips import Clip, StorageAsset
from app.models.enums import (
    AssetStatus,
    AuthTokenPurpose,
    CandidateStatus,
    SegmentStatus,
    TaskStatus,
    UserStatus,
)
from app.models.identity import AuthSession, AuthToken, RefreshToken, User
from app.models.media import MediaSegment
from app.models.system import AuditLog, RateLimitCounter, Task
from app.services import account_data
from app.services.auth import issue_auth_token
from app.tasks.queue import ClaimedTask, PermanentTaskError, task_handler

log = structlog.get_logger(__name__)

AUDIT_PII_RETENTION_DAYS = 365
# Fallback when a plan has no clip_retention_days (should be seeded).
DEFAULT_HIGHLIGHT_RETENTION_DAYS = 7


def _uuid(task: ClaimedTask, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(task.payload[field]))
    except (KeyError, ValueError) as exc:
        raise PermanentTaskError(f"Invalid payload field {field!r}") from exc


def _link(ctx: AppContext, path: str, token: str) -> str:
    return f"{ctx.settings.public_app_url.rstrip('/')}{path}?{urlencode({'token': token})}"


async def _active_user(ctx: AppContext, user_id: uuid.UUID) -> User | None:
    async with ctx.db.system_tx() as session:
        user = await session.get(User, user_id)
    return user if user is not None and user.status is UserStatus.ACTIVE else None


@task_handler("email.verification")
async def send_verification_email(ctx: AppContext, task: ClaimedTask) -> None:
    user = await _active_user(ctx, _uuid(task, "user_id"))
    if user is None or user.email_verified_at is not None:
        return
    ttl_hours = ctx.settings.email_verification_ttl_hours
    # The raw token is created here, right before sending: it never sits in
    # the queue, only its hash is stored.
    async with ctx.db.system_tx() as session:
        token = await issue_auth_token(
            session, user, AuthTokenPurpose.EMAIL_VERIFICATION, timedelta(hours=ttl_hours)
        )
    await ctx.mailer.send(
        templates.verification_email(user.email, _link(ctx, "/verify-email", token), ttl_hours)
    )


@task_handler("email.password_reset")
async def send_password_reset_email(ctx: AppContext, task: ClaimedTask) -> None:
    user = await _active_user(ctx, _uuid(task, "user_id"))
    if user is None:
        return
    ttl_minutes = ctx.settings.password_reset_ttl_minutes
    async with ctx.db.system_tx() as session:
        token = await issue_auth_token(
            session, user, AuthTokenPurpose.PASSWORD_RESET, timedelta(minutes=ttl_minutes)
        )
    await ctx.mailer.send(
        templates.password_reset_email(
            user.email, _link(ctx, "/reset-password", token), ttl_minutes
        )
    )


@task_handler("email.password_changed")
async def send_password_changed_email(ctx: AppContext, task: ClaimedTask) -> None:
    user = await _active_user(ctx, _uuid(task, "user_id"))
    if user is not None:
        await ctx.mailer.send(templates.password_changed_email(user.email))


@task_handler("account.export_data")
async def export_account_data(ctx: AppContext, task: ClaimedTask) -> None:
    await account_data.generate_export(
        ctx,
        asset_id=_uuid(task, "asset_id"),
        user_id=_uuid(task, "user_id"),
        organization_id=_uuid(task, "organization_id"),
    )


@task_handler("account.delete")
async def delete_account(ctx: AppContext, task: ClaimedTask) -> None:
    await account_data.erase_account(
        ctx, user_id=_uuid(task, "user_id"), organization_id=_uuid(task, "organization_id")
    )


@task_handler("clip.auto_render")
async def auto_render_highlight(ctx: AppContext, task: ClaimedTask) -> None:
    """Default-style render for a highlight when auto-publish is armed."""
    from app.core.errors import AppError
    from app.models.enums import ClipStatus, MembershipRole, PlatformRole
    from app.models.identity import Membership
    from app.services.auth import Principal
    from app.services.clip_render import start_highlight_render

    highlight_id = _uuid(task, "highlight_id")
    organization_id = _uuid(task, "organization_id")
    async with ctx.db.system_tx() as session:
        existing = (
            await session.execute(
                select(Clip)
                .where(
                    Clip.highlight_candidate_id == highlight_id,
                    Clip.organization_id == organization_id,
                    Clip.deleted_at.is_(None),
                    Clip.status.in_(
                        (ClipStatus.QUEUED, ClipStatus.RENDERING, ClipStatus.READY)
                    ),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return
    async with ctx.db.system_tx() as session:
        owner = (
            await session.execute(
                select(Membership)
                .where(
                    Membership.organization_id == organization_id,
                    Membership.role == MembershipRole.OWNER,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
    if owner is None:
        log.info("auto_render_skipped", reason="no_owner", highlight_id=str(highlight_id))
        return
    principal = Principal(
        user_id=owner.user_id,
        organization_id=organization_id,
        session_id=owner.id,
        platform_role=PlatformRole.USER,
        membership_role=MembershipRole.OWNER,
        email_verified=True,
    )
    try:
        started = await start_highlight_render(ctx, principal, highlight_id)
    except AppError as exc:
        if exc.status_code < 500:
            log.info("auto_render_skipped", highlight_id=str(highlight_id), code=exc.code)
            return
        raise
    log.info(
        "auto_render_queued",
        highlight_id=str(highlight_id),
        clip_id=str(started.clip_id),
        created=started.created,
    )


@task_handler("social.publish")
async def publish_social_clip(ctx: AppContext, task: ClaimedTask) -> None:
    """Upload a queued social publication to YouTube / TikTok / Instagram."""
    from datetime import UTC

    from app.models.clips import Clip, ClipVersion, SocialAccount, SocialPublication, StorageAsset
    from app.models.enums import PublicationStatus, SocialAccountStatus
    from app.services import social as social_service
    from app.services import social_upload

    publication_id = _uuid(task, "publication_id")
    async with ctx.db.system_tx() as session:
        pub = await session.get(SocialPublication, publication_id)
        if pub is None:
            raise PermanentTaskError("publication missing")
        if pub.status in (
            PublicationStatus.PUBLISHED,
            PublicationStatus.CANCELED,
            PublicationStatus.MANUAL_REQUIRED,
        ):
            return
        if pub.status is PublicationStatus.SCHEDULED:
            return
        account = await session.get(SocialAccount, pub.social_account_id)
        pub.attempts = (pub.attempts or 0) + 1
        pub.status = PublicationStatus.UPLOADING
        await session.flush()

        token = None
        refresh = None
        token_expires_at = None
        if account is not None and account.status is SocialAccountStatus.CONNECTED:
            token = social_service.unseal_token(ctx.settings, account.access_token_encrypted)
            refresh = social_service.unseal_token(ctx.settings, account.refresh_token_encrypted)
            token_expires_at = account.token_expires_at

        if not token or token == "dev-token":
            pub.status = PublicationStatus.MANUAL_REQUIRED
            pub.last_error = (
                "Compte social non connecté ou jeton de développement. "
                "Connectez YouTube, TikTok ou Instagram dans Paramètres, "
                "ou téléchargez le clip pour le publier manuellement."
            )
            await session.flush()
            return

        account_id = account.id if account is not None else None
        clip = await session.get(Clip, pub.clip_id) if pub.clip_id else None
        version = None
        if clip is not None and clip.current_version_id is not None:
            version = await session.get(ClipVersion, clip.current_version_id)
        asset = None
        if version is not None and version.video_asset_id is not None:
            asset = await session.get(StorageAsset, version.video_asset_id)
        if asset is None or ctx.storage is None:
            pub.status = PublicationStatus.FAILED
            pub.last_error = "Fichier clip introuvable pour la publication."
            await session.flush()
            raise PermanentTaskError("clip asset missing")

        storage_key = asset.key
        title = pub.title or (clip.title if clip else "Clip STREAMCLIP")
        description = pub.description or (clip.description if clip else "")
        external_account_id = account.external_account_id if account is not None else ""
        platform = pub.platform
        tiktok_options = dict(pub.post_options or {})

    video_bytes = None
    video_url = None
    tiktok_post = None

    async def _keep_tokens(
        access: str, rotated: str | None, expires: datetime | None
    ) -> None:
        nonlocal token, refresh
        token = access
        if rotated:
            refresh = rotated
        if account_id is None:
            return
        async with ctx.db.system_tx() as session:
            acc = await session.get(SocialAccount, account_id)
            if acc is None:
                return
            acc.access_token_encrypted = social_service.seal_token(ctx.settings, token)
            if refresh:
                acc.refresh_token_encrypted = social_service.seal_token(ctx.settings, refresh)
            if expires is not None:
                acc.token_expires_at = expires
            await session.flush()

    try:
        if social_upload.tiktok_token_expired(token_expires_at):
            if platform.value == "tiktok" and refresh:
                access, rotated, expires = await social_upload.refresh_tiktok_token(
                    ctx.settings, refresh_token=refresh
                )
                await _keep_tokens(access, rotated, expires)
            elif platform.value == "youtube" and refresh:
                access, rotated, expires = await social_upload.refresh_youtube_token(
                    ctx.settings, refresh_token=refresh
                )
                await _keep_tokens(access, rotated, expires)
            elif platform.value == "instagram":
                access, rotated, expires = await social_upload.refresh_instagram_token(token)
                await _keep_tokens(access, rotated, expires)
        if platform.value == "tiktok":
            privacy = str(tiktok_options.get("privacy_level") or "")
            if not privacy or not tiktok_options.get("consented"):
                raise social_upload.UploadManualRequired(
                    "Publication TikTok refusée : le formulaire de consentement est requis."
                )
            username = str(tiktok_options.get("creator_username") or "")
            if tiktok_options.get("auto"):
                creator = await social_upload.query_tiktok_creator(token)
                if creator.privacy_level_options and privacy not in creator.privacy_level_options:
                    privacy = (
                        "SELF_ONLY"
                        if "SELF_ONLY" in creator.privacy_level_options
                        else creator.privacy_level_options[0]
                    )
                if creator.username:
                    username = creator.username
            video_bytes = await ctx.storage.get_object(storage_key)
            tiktok_post = social_upload.TikTokPost(
                title=title,
                privacy_level=privacy,
                allow_comment=bool(tiktok_options.get("allow_comment")),
                allow_duet=bool(tiktok_options.get("allow_duet")),
                allow_stitch=bool(tiktok_options.get("allow_stitch")),
                brand_organic=bool(tiktok_options.get("brand_organic")),
                brand_content=bool(tiktok_options.get("brand_content")),
                video_bytes=video_bytes,
                creator_username=username,
            )
        elif platform.value == "instagram" or social_upload.platform_needs_bytes(platform):
            video_bytes = await ctx.storage.get_object(storage_key)
        else:
            video_url = await ctx.storage.presigned_download_url(storage_key, expires_seconds=3600)
        result = await social_upload.upload_clip(
            ctx.settings,
            platform=platform,
            access_token=token,
            refresh_token=None,
            external_account_id=external_account_id,
            title=title,
            description=description,
            video_bytes=video_bytes,
            video_url=video_url,
            tiktok=tiktok_post,
        )
    except social_upload.UploadManualRequired as exc:
        async with ctx.db.system_tx() as session:
            pub = await session.get(SocialPublication, publication_id)
            if pub is None:
                return
            pub.status = PublicationStatus.MANUAL_REQUIRED
            pub.last_error = exc.message[:1000]
            if account_id is not None:
                acc = await session.get(SocialAccount, account_id)
                if acc is not None:
                    acc.last_error = exc.message[:1000]
            await session.flush()
        return
    except social_upload.UploadTransientError as exc:
        async with ctx.db.system_tx() as session:
            pub = await session.get(SocialPublication, publication_id)
            if pub is None:
                return
            pub.status = PublicationStatus.FAILED
            pub.last_error = str(exc)[:1000]
            await session.flush()
        raise

    async with ctx.db.system_tx() as session:
        pub = await session.get(SocialPublication, publication_id)
        if pub is None:
            return
        pub.external_post_id = result.external_post_id[:128]
        pub.external_url = result.external_url[:500]
        if result.inbox:
            pub.status = PublicationStatus.MANUAL_REQUIRED
            pub.last_error = (
                "TikTok a reçu la vidéo dans votre boîte de réception. "
                "Ouvrez TikTok pour terminer la publication : l'application "
                "ne peut pas encore publier directement sur un compte public."
            )[:1000]
            await session.flush()
            return
        pub.last_error = None
        if result.pending:
            pub.status = PublicationStatus.PROCESSING
            from app.tasks.queue import enqueue

            await enqueue(
                session,
                "social.tiktok_status",
                {"publication_id": str(pub.id)},
                queue="social",
                organization_id=pub.organization_id,
                idempotency_key=f"tiktok-status:{pub.id}:{result.external_post_id}",
                max_attempts=12,
            )
            await session.flush()
            return
        pub.status = PublicationStatus.PUBLISHED
        pub.published_at = datetime.now(UTC)
        if account_id is not None and (result.access_token or result.token_expires_at):
            acc = await session.get(SocialAccount, account_id)
            if acc is not None:
                if result.access_token:
                    acc.access_token_encrypted = social_service.seal_token(
                        ctx.settings, result.access_token
                    )
                if result.refresh_token:
                    acc.refresh_token_encrypted = social_service.seal_token(
                        ctx.settings, result.refresh_token
                    )
                if result.token_expires_at:
                    acc.token_expires_at = result.token_expires_at
                acc.last_error = None
        await session.flush()


@task_handler("social.tiktok_status")
async def poll_tiktok_publish(ctx: AppContext, task: ClaimedTask) -> None:
    """Poll Direct Post until TikTok finishes processing the upload."""
    from urllib.parse import quote

    from app.models.clips import SocialAccount, SocialPublication
    from app.models.enums import PublicationStatus, SocialAccountStatus
    from app.services import social as social_service
    from app.services import social_upload

    publication_id = _uuid(task, "publication_id")
    async with ctx.db.system_tx() as session:
        pub = await session.get(SocialPublication, publication_id)
        if pub is None or pub.status in (
            PublicationStatus.PUBLISHED,
            PublicationStatus.CANCELED,
            PublicationStatus.FAILED,
            PublicationStatus.MANUAL_REQUIRED,
        ):
            return
        account = await session.get(SocialAccount, pub.social_account_id)
        token = None
        if account is not None and account.status is SocialAccountStatus.CONNECTED:
            token = social_service.unseal_token(ctx.settings, account.access_token_encrypted)
        publish_id = pub.external_post_id or ""
        username = str((pub.post_options or {}).get("creator_username") or "")
    if not token or not publish_id:
        raise PermanentTaskError("tiktok status missing token or publish id")
    status, post_id, reason = await social_upload.fetch_tiktok_status(token, publish_id)
    async with ctx.db.system_tx() as session:
        pub = await session.get(SocialPublication, publication_id)
        if pub is None:
            return
        if status == "PUBLISH_COMPLETE":
            pub.status = PublicationStatus.PUBLISHED
            pub.published_at = datetime.now(UTC)
            pub.last_error = None
            handle = username.strip().lstrip("@")
            if handle and post_id:
                pub.external_url = (
                    f"https://www.tiktok.com/@{quote(handle)}/video/{quote(post_id)}"
                )[:500]
            await session.flush()
            return
        if status == "FAILED":
            pub.status = PublicationStatus.FAILED
            pub.last_error = (reason or "TikTok a refusé la publication.")[:1000]
            await session.flush()
            return
        if status == "SEND_TO_USER_INBOX":
            pub.status = PublicationStatus.MANUAL_REQUIRED
            pub.last_error = (
                "TikTok a déposé la vidéo dans la boîte de réception. "
                "Ouvrez TikTok pour terminer la publication."
            )
            await session.flush()
            return
    raise RuntimeError(f"tiktok still processing: {status}")


@task_handler("ingest.poll_watch_sources")
async def poll_watch_sources(ctx: AppContext, _task: ClaimedTask) -> None:
    """Ping saved Streamlink URLs without EC2; boot or stop spots from the result."""
    from app.services.watch_poll import poll_watch_sources as run_poll

    await run_poll(ctx)


@task_handler("ingest.ensure_node")
async def ensure_dedicated_ingest_node(ctx: AppContext, task: ClaimedTask) -> None:
    """Launch (or relaunch) the org's dedicated spot when plan + hours allow.

    Gated inside ensure_dedicated_node (active subscription + remaining quota).
    """
    from app.core.errors import PermissionDeniedError
    from app.services import ingest_nodes

    organization_id = _uuid(task, "organization_id")
    raw_session = task.payload.get("stream_session_id")
    raw_slot = task.payload.get("slot")
    async with ctx.db.system_tx() as session:
        slot = 0
        if isinstance(raw_slot, int) or (isinstance(raw_slot, str) and str(raw_slot).isdigit()):
            slot = int(raw_slot)
        elif raw_session:
            from app.models.media import StreamSession

            stream = await session.get(StreamSession, _uuid(task, "stream_session_id"))
            title = (stream.title or "") if stream is not None else ""
            if title.startswith("slot:"):
                try:
                    slot = int(title.split(":", 1)[1])
                except ValueError:
                    slot = 0
        cap = await ingest_nodes.plan_live_cap(session, organization_id)
        if slot >= cap:
            return
        try:
            await ingest_nodes.ensure_dedicated_node(
                session,
                ctx.settings,
                organization_id=organization_id,
                start=True,
                slot=slot,
            )
        except PermissionDeniedError as exc:
            # No plan / exhausted hours — drop the task permanently.
            raise PermanentTaskError(str(getattr(exc, "code", None) or exc)) from exc


@task_handler("ingest.finalize_interrupted")
async def finalize_interrupted_live(ctx: AppContext, task: ClaimedTask) -> None:
    """Complete a soft-interrupted live only if it never resumed."""
    from app.models.enums import StreamEndReason, StreamSessionStatus
    from app.models.media import StreamSession
    from app.services import ingest as ingest_service
    from app.services import ingest_nodes

    session_id = _uuid(task, "stream_session_id")
    async with ctx.db.system_tx() as session:
        stream = await session.get(StreamSession, session_id)
        if stream is None:
            return
        if stream.status is not StreamSessionStatus.INTERRUPTED:
            return
        from app.models.identity import OrganizationSettings
        from app.services.watch_poll import held_watch_slots

        settings_row = await session.get(OrganizationSettings, stream.organization_id)
        profile = settings_row.preference_profile if settings_row is not None else None
        if ingest_service.session_slot(stream) in held_watch_slots(profile):
            # Streamlink flaps must not end a broadcast the platform still lists.
            await ingest_service.resume_session(session, stream)
            return
        await ingest_service.close_session(
            session, stream, reason=StreamEndReason.PUBLISHER_ENDED
        )
        kicks = await ingest_nodes.schedule_idle_termination(
            session, organization_id=stream.organization_id
        )
    ingest_nodes.kick_publishers(ctx.settings, kicks)


@task_handler("analysis.segment")
async def analyze_live_segment(_ctx: AppContext, task: ClaimedTask) -> None:
    """Deprecated: live analysis runs on the per-user EC2 :8080 agent only.

    Stale queue rows (from the old Vercel FFmpeg path) are dropped permanently.
    New segments are analyzed on-box and persisted via /ingest/hooks/segment-analysis.
    """
    log.info(
        "analysis_segment_skipped_onbox_only",
        stream_session_id=task.payload.get("stream_session_id"),
        sequence=task.payload.get("sequence"),
    )
    raise PermanentTaskError("onbox_only: analysis runs on dedicated EC2 :8080")


@task_handler("analysis.transcribe")
async def transcribe_window(ctx: AppContext, task: ClaimedTask) -> None:
    """Run ASR for one analysis window. Skips honestly when audio is missing."""
    import base64
    from datetime import UTC

    from app.models.analysis import AnalysisJob, AnalysisWindow
    from app.models.clips import StorageAsset
    from app.models.enums import AssetKind, AssetStatus, JobStatus, WindowStatus
    from app.services import analysis as analysis_service
    from app.services.asr import details_to_json_bytes, transcript_to_details
    from app.storage.s3 import tenant_key

    job_id = _uuid(task, "job_id")
    window_id = _uuid(task, "window_id")
    now = datetime.now(UTC)

    async with ctx.db.system_tx() as session:
        job = await session.get(AnalysisJob, job_id)
        window = await session.get(AnalysisWindow, window_id)
        if job is None or window is None:
            raise PermanentTaskError("Analysis job or window missing")
        if job.status in (
            JobStatus.SUCCEEDED,
            JobStatus.SKIPPED,
            JobStatus.CANCELED,
        ):
            return
        # Live windows are filled by the on-box agent. A leftover queued task
        # must not flip an analyzed window back to skipped, and must not mark
        # a still-open window skipped before frames/Luna land.
        if window.status in (WindowStatus.ANALYZED, WindowStatus.QUEUED):
            injected = (job.details or {}).get("audio_b64")
            if not (isinstance(injected, str) and injected):
                job.status = JobStatus.SKIPPED
                job.error_code = "onbox_pipeline"
                job.error_message = (
                    "La transcription du live tourne sur l'instance dédiée "
                    "(images + ASR + Luna), pas dans cette file."
                )
                job.finished_at = now
                await session.flush()
                return
        job.status = JobStatus.RUNNING
        job.started_at = now
        window.status = WindowStatus.ANALYZING
        await session.flush()

        audio: bytes | None = None
        content_type = "audio/wav"
        # Test / agent injection: optional base64 audio on the job details.
        injected = (job.details or {}).get("audio_b64")
        if isinstance(injected, str) and injected:
            try:
                audio = base64.b64decode(injected, validate=True)
            except Exception as exc:
                await analysis_service.mark_job_failed(
                    session,
                    job,
                    window,
                    code="invalid_injected_audio",
                    message=str(exc),
                )
                return
            content_type = str((job.details or {}).get("audio_content_type") or content_type)
        else:
            _unused, storage_key = await analysis_service.load_audio_for_window(session, window)
            if storage_key and ctx.storage is not None:
                try:
                    audio = await ctx.storage.get_object(storage_key)
                    content_type = "audio/mpeg"
                except Exception as exc:
                    log.warning("asr_segment_read_failed", key=storage_key, error=str(exc))
                    audio = None

        if not audio:
            await analysis_service.mark_job_skipped(
                session,
                job,
                window,
                code="no_media_segment",
                message=(
                    "Aucun segment audio n'est encore disponible pour cette fenêtre. "
                    "La transcription sera possible quand le buffer d'ingestion écrira les médias."
                ),
            )
            return

    transcript = await ctx.asr.transcribe(audio, content_type=content_type)
    details = transcript_to_details(transcript)

    async with ctx.db.system_tx() as session:
        job = await session.get_one(AnalysisJob, job_id)
        window = await session.get_one(AnalysisWindow, window_id)
        if transcript.skipped:
            await analysis_service.mark_job_skipped(
                session,
                job,
                window,
                code=transcript.skip_reason or "asr_skipped",
                message=(
                    "ASR n'a produit aucune transcription (fournisseur inactif ou sans résultat)."
                ),
            )
            job.provider = transcript.provider
            job.model = transcript.model
            job.details = details
            await session.flush()
            return

        if ctx.storage is not None:
            key = tenant_key(
                job.organization_id,
                "transcripts",
                str(window.stream_session_id),
                f"{window.sequence}.json",
            )
            body = details_to_json_bytes(details)
            await ctx.storage.put_object(
                key, body, content_type="application/json", short_retention=True
            )
            session.add(
                StorageAsset(
                    organization_id=job.organization_id,
                    kind=AssetKind.TRANSCRIPT,
                    status=AssetStatus.AVAILABLE,
                    bucket=ctx.storage.bucket,
                    key=key,
                    content_type="application/json",
                    size_bytes=len(body),
                    details={"window_id": str(window.id), "job_id": str(job.id)},
                )
            )

        await analysis_service.mark_job_succeeded(
            session,
            job,
            window,
            provider=transcript.provider,
            model=transcript.model,
            audio_ms=transcript.audio_ms,
            cost_usd=transcript.cost_usd,
            details=details,
        )


@task_handler("maintenance.cleanup")
async def cleanup(ctx: AppContext, _task: ClaimedTask) -> None:
    """Housekeeping: drop expired secrets and counters, enforce retention."""
    now = datetime.now(UTC)
    removed: dict[str, int] = {}

    def count(result: object) -> int:
        return int(getattr(result, "rowcount", 0) or 0)

    async with ctx.db.system_tx() as session:
        removed["refresh_tokens"] = count(
            await session.execute(
                delete(RefreshToken).where(RefreshToken.expires_at < now - timedelta(days=1))
            )
        )
        removed["auth_tokens"] = count(
            await session.execute(
                delete(AuthToken).where(AuthToken.expires_at < now - timedelta(days=7))
            )
        )
        removed["auth_sessions"] = count(
            await session.execute(
                delete(AuthSession).where(
                    or_(
                        AuthSession.expires_at < now - timedelta(days=30),
                        AuthSession.revoked_at < now - timedelta(days=30),
                    )
                )
            )
        )
        removed["rate_limit_counters"] = count(
            await session.execute(delete(RateLimitCounter).where(RateLimitCounter.expires_at < now))
        )
        removed["tasks"] = count(
            await session.execute(
                delete(Task).where(
                    Task.status == TaskStatus.SUCCEEDED,
                    Task.finished_at < now - timedelta(days=7),
                )
            )
        )
        # Data minimisation: network identifiers leave the audit trail after a year.
        removed["audit_pii"] = count(
            await session.execute(
                update(AuditLog)
                .where(
                    AuditLog.occurred_at < now - timedelta(days=AUDIT_PII_RETENTION_DAYS),
                    AuditLog.ip.is_not(None),
                )
                .values(ip=None, user_agent=None)
            )
        )
        expired_assets = (
            await session.execute(
                select(StorageAsset.id, StorageAsset.key)
                .where(StorageAsset.status == AssetStatus.AVAILABLE, StorageAsset.expires_at < now)
                .limit(500)
            )
        ).all()
        expired_segments = (
            await session.execute(
                select(MediaSegment.id, MediaSegment.storage_key)
                .where(
                    MediaSegment.status == SegmentStatus.AVAILABLE,
                    MediaSegment.expires_at < now,
                    or_(
                        MediaSegment.pinned_until.is_(None),
                        MediaSegment.pinned_until < now,
                    ),
                )
                .limit(500)
            )
        ).all()

    # Delete the object first, then record it: a crash in between only means
    # the (idempotent) deletion is repeated on the next run.
    if ctx.storage is not None:
        for asset_id, key in expired_assets:
            await ctx.storage.delete_object(key)
            async with ctx.db.system_tx() as session:
                await session.execute(
                    update(StorageAsset)
                    .where(StorageAsset.id == asset_id)
                    .values(status=AssetStatus.DELETED, deleted_at=now)
                )
        removed["storage_assets"] = len(expired_assets)

        for seg_id, key in expired_segments:
            await ctx.storage.delete_object(key)
            async with ctx.db.system_tx() as session:
                await session.execute(
                    update(MediaSegment)
                    .where(MediaSegment.id == seg_id)
                    .values(status=SegmentStatus.DELETED, deleted_at=now)
                )
        removed["media_segments"] = len(expired_segments)
    else:
        removed["storage_assets"] = 0
        removed["media_segments"] = 0

    from app.services import ingest_nodes

    kicks: list[ingest_nodes.PublisherKick] = []
    async with ctx.db.system_tx() as session:
        from app.services import ingest as ingest_service

        stale = await ingest_service.close_stale_sessions(session)
        orgs = {stream.organization_id for stream in stale}
        for organization_id in orgs:
            kicks.extend(
                await ingest_nodes.schedule_idle_termination(
                    session, organization_id=organization_id
                )
            )
        removed["stale_sessions"] = len(stale)
        terminated, due = await ingest_nodes.terminate_due_nodes(session, ctx.settings)
        kicks.extend(due)
        removed["ingest_spots"] = terminated

        # Highlights / clips: free=7d, paid longer (plans.clip_retention_days).
        plan_rows = (
            await session.execute(
                select(Subscription.organization_id, Plan.clip_retention_days)
                .join(Plan, Plan.id == Subscription.plan_id)
                .where(Subscription.ended_at.is_(None))
            )
        ).all()
        purged_highlights = 0
        purged_clips = 0
        for organization_id, retention_days in plan_rows:
            days = retention_days if retention_days is not None else DEFAULT_HIGHLIGHT_RETENTION_DAYS
            cutoff = now - timedelta(days=days)
            hl = await session.execute(
                update(HighlightCandidate)
                .where(
                    HighlightCandidate.organization_id == organization_id,
                    HighlightCandidate.created_at < cutoff,
                    HighlightCandidate.status.in_(
                        (
                            CandidateStatus.CANDIDATE,
                            CandidateStatus.APPROVED,
                            CandidateStatus.REFINING,
                        )
                    ),
                )
                .values(
                    status=CandidateStatus.REJECTED,
                    rejection_reason="retention_expired",
                )
            )
            purged_highlights += int(getattr(hl, "rowcount", 0) or 0)
            cl = await session.execute(
                update(Clip)
                .where(
                    Clip.organization_id == organization_id,
                    Clip.expires_at.is_(None),
                    Clip.created_at < cutoff,
                )
                .values(expires_at=cutoff)
            )
            purged_clips += int(getattr(cl, "rowcount", 0) or 0)
        removed["highlights_expired"] = purged_highlights
        removed["clips_retention_tagged"] = purged_clips

    ingest_nodes.kick_publishers(ctx.settings, kicks)
    log.info("maintenance_cleanup", **removed)
