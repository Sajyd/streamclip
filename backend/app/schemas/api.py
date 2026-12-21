"""Request and response models of the public API."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

# Upper bounds stop oversized inputs early; the real password policy lives in
# app.security.passwords.
Email = Annotated[str, Field(min_length=3, max_length=320)]
# Passwords are taken exactly as typed: surrounding spaces are part of them.
Password = Annotated[str, StringConstraints(strip_whitespace=False, min_length=1, max_length=512)]
OpaqueToken = Annotated[str, Field(min_length=20, max_length=200)]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Message(ApiModel):
    message: str


class UrlResponse(ApiModel):
    url: str


class DemoMediaResponse(ApiModel):
    """Presigned landing-page demo videos (stream → highlight)."""

    stream_url: str
    highlight_url: str


# --- Authentication ----------------------------------------------------------


class RegisterRequest(ApiModel):
    email: Email
    password: Password
    display_name: Annotated[str | None, Field(max_length=120)] = None
    accept_terms: bool
    marketing_opt_in: bool = False


class LoginRequest(ApiModel):
    email: Email
    password: Password


class GoogleStartRequest(ApiModel):
    accept_terms: bool = False
    next: Annotated[str | None, Field(max_length=200)] = None


class GoogleStartResponse(ApiModel):
    authorize_url: str


class GoogleCallbackRequest(ApiModel):
    code: Annotated[str, Field(min_length=1, max_length=2048)]
    state: Annotated[str, Field(min_length=1, max_length=4096)]


class RefreshRequest(ApiModel):
    refresh_token: OpaqueToken


class TokenRequest(ApiModel):
    token: OpaqueToken


class ForgotPasswordRequest(ApiModel):
    email: Email


class ResetPasswordRequest(ApiModel):
    token: OpaqueToken
    new_password: Password


class ChangePasswordRequest(ApiModel):
    current_password: Password
    new_password: Password


class PasswordConfirmation(ApiModel):
    password: Password


class Tokens(ApiModel):
    token_type: Literal["Bearer"] = "Bearer"
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime
    session_id: uuid.UUID


class UserOut(ApiModel):
    id: uuid.UUID
    email: str
    display_name: str | None
    locale: str
    timezone: str
    email_verified: bool
    # False for an account that only signs in with Google.
    has_password: bool
    platform_role: str
    created_at: datetime


class AuthResponse(ApiModel):
    user: UserOut
    tokens: Tokens


class GoogleAuthResponse(ApiModel):
    user: UserOut
    tokens: Tokens
    next_path: str
    created: bool


class SessionOut(ApiModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime | None
    ip: str | None
    user_agent: str | None
    current: bool


# --- Account -----------------------------------------------------------------


class OrganizationOut(ApiModel):
    id: uuid.UUID
    name: str
    role: str


class Capabilities(ApiModel):
    registration_open: bool
    email_delivery: bool
    billing: bool
    # True while payments run in Stripe test mode: no real money moves.
    billing_test_mode: bool
    storage: bool
    # Live ingestion and clip generation. False until that pipeline is
    # deployed: the web application then says so instead of offering it.
    live_processing: bool
    # Control plane for STREAMCLIP ingest keys (OBS destinations). Independent
    # of live_processing: keys can be issued before MediaMTX accepts traffic.
    ingest_keys: bool
    # True when the shared edge RTMP URL is configured (OBS can connect).
    ingest_online: bool
    # Stable edge RTMP URL for OBS (same for every org).
    ingest_rtmp_url: str | None = None
    # Optional status / docs URL (not the OBS server field).
    ingest_api_url: str | None
    # Official OAuth for social networks (YouTube / TikTok / Instagram).
    social_oauth: bool
    # Sign-in / sign-up with Google. True when a Google OAuth client is configured.
    google_login: bool


class MetaResponse(ApiModel):
    name: str
    environment: str
    capabilities: Capabilities
    password_min_length: int
    terms_version: str


class OnboardingOut(ApiModel):
    completed: bool
    step: str
    referral_source: str | None = None
    usage: str | None = None
    software: str | None = None
    social_platforms: list[str] = []
    ingest_ready: bool = False
    premium_choice: Literal["free", "premium"] | None = None
    live_detected: bool = False
    highlight_min_score: Literal[0.25, 0.5, 0.75] = 0.25
    completed_at: str | None = None


class UpdateOnboardingRequest(ApiModel):
    step: Annotated[str | None, Field(max_length=64)] = None
    referral_source: (
        Literal[
            "youtube",
            "twitch",
            "tiktok",
            "instagram",
            "x",
            "discord",
            "friend",
            "search",
            "other",
        ]
        | None
    ) = None
    usage: (
        Literal[
            "gaming",
            "vlog",
            "podcast",
            "concert",
            "interview",
            "just_chatting",
            "irl",
            "conference",
            "other",
        ]
        | None
    ) = None
    software: Literal["obs", "streamlabs"] | None = None
    social_platforms: list[Literal["youtube", "tiktok", "instagram"]] | None = None
    ingest_ready: bool | None = None
    premium_choice: Literal["free", "premium"] | None = None
    live_detected: bool | None = None
    highlight_min_score: Literal[0.25, 0.5, 0.75] | None = None
    complete: bool = False


class MeResponse(ApiModel):
    user: UserOut
    organization: OrganizationOut
    capabilities: Capabilities
    onboarding: OnboardingOut


class ClipPublicationOut(ApiModel):
    platform: str
    status: str
    external_url: str | None = None
    last_error: str | None = None
    has_remote_post: bool = False


class ClipLiveOut(ApiModel):
    id: uuid.UUID
    title: str
    started_at: datetime | None = None


class ClipOut(ApiModel):
    id: uuid.UUID
    title: str
    description: str
    status: str
    category: str
    score: float
    start_ms: int
    end_ms: int
    duration_ms: int | None
    is_favorite: bool
    thumbnail_available: bool
    download_available: bool
    created_at: datetime
    stream_session_id: uuid.UUID | None
    error: str | None = None
    preview_url: str | None = None
    live_title: str | None = None
    publications: list[ClipPublicationOut] = []


class ClipList(ApiModel):
    items: list[ClipOut]
    total: int = 0
    next_offset: int | None = None
    lives: list[ClipLiveOut] = []


class HighlightOut(ApiModel):
    id: uuid.UUID
    stream_session_id: uuid.UUID
    title: str
    description: str
    category: str
    score: float
    start_ms: int
    end_ms: int
    relative_start_ms: int
    relative_end_ms: int
    segment_sequence: int
    hashtags: list[str] = []
    words: list[dict[str, Any]] = []
    camera: dict[str, Any] = {}
    media_available: bool = False
    created_at: datetime
    live_title: str | None = None
    clip_id: uuid.UUID | None = None
    clip_status: str | None = None
    triggers: list[str] = []
    content_category: str | None = None
    layout_mode: Literal["dual", "focus", "full"] = "full"
    reaction: Literal["like", "dislike"] | None = None


class HighlightList(ApiModel):
    items: list[HighlightOut]
    next_offset: int | None = None
    total: int = 0


class HighlightStyle(ApiModel):
    font: Literal["komika", "impact", "montserrat", "bebas", "system"] = "komika"
    caption_color: Annotated[str, Field(max_length=16)] = "#FFFFFF"
    highlight_color: Annotated[str, Field(max_length=16)] = "#FFE566"
    caption_animation: Literal["none", "scale", "bounce", "fade"] = "scale"
    caption_position: Literal["center", "top", "bottom"] = "center"
    gameplay_fit: Literal["height", "width"] = "height"
    gameplay_scale: Annotated[float, Field(ge=0.6, le=1.8)] = 1.0
    gameplay_offset_x: Annotated[float, Field(ge=-40, le=40)] = 0.0
    gameplay_offset_y: Annotated[float, Field(ge=-40, le=40)] = 0.0
    camera_scale: Annotated[float, Field(ge=0.6, le=1.8)] = 1.0
    camera_offset_x: Annotated[float, Field(ge=-40, le=40)] = 0.0
    camera_offset_y: Annotated[float, Field(ge=-40, le=40)] = 0.0


class HighlightDefaultStyleOut(ApiModel):
    saved: bool = False
    style: HighlightStyle = Field(default_factory=lambda: HighlightStyle())


class HighlightReactionRequest(ApiModel):
    """Null clears a previous like or dislike."""

    reaction: Literal["like", "dislike"] | None = None


class HighlightReactionOut(ApiModel):
    id: uuid.UUID
    reaction: Literal["like", "dislike"] | None = None


class HighlightRenderRequest(ApiModel):
    gameplay_fit: Literal["height", "width"] = "height"
    style: HighlightStyle | None = None


class HighlightRenderOut(ApiModel):
    clip_id: uuid.UUID
    status: str
    created: bool
    message: str


class RenderCallbackRequest(ApiModel):
    clip_id: uuid.UUID
    version_id: uuid.UUID
    status: Literal["ready", "failed"]
    size_bytes: int | None = None
    error: str | None = None


class SocialAccountOut(ApiModel):
    id: uuid.UUID
    platform: str
    status: str
    display_name: str
    connected_at: datetime
    auto_publish: bool = False
    last_error: str | None = None


class SocialAccountList(ApiModel):
    items: list[SocialAccountOut]
    oauth_available: bool
    platforms: list[str]
    # Paid plans only. Free clips are watermarked and are never auto-posted.
    auto_publish_available: bool = False


class SocialConnectOut(ApiModel):
    authorize_url: str
    platform: str


class SocialAutoPublishRequest(ApiModel):
    platforms: list[Literal["youtube", "tiktok", "instagram"]] = []


class TikTokPublishOptions(ApiModel):
    """Direct Post fields. Privacy has no default: the client must send a choice."""

    title: Annotated[str, Field(max_length=150)] = ""
    privacy_level: Literal[
        "PUBLIC_TO_EVERYONE",
        "MUTUAL_FOLLOW_FRIENDS",
        "FOLLOWER_OF_CREATOR",
        "SELF_ONLY",
    ]
    allow_comment: bool = False
    allow_duet: bool = False
    allow_stitch: bool = False
    disclose_commercial: bool = False
    brand_organic: bool = False
    brand_content: bool = False


class TikTokCreatorOut(ApiModel):
    nickname: str
    username: str
    avatar_url: str
    privacy_level_options: list[str]
    comment_disabled: bool
    duet_disabled: bool
    stitch_disabled: bool
    max_video_post_duration_sec: int
    can_post: bool
    block_reason: str | None = None
    video_duration_sec: float
    duration_exceeds_max: bool
    watermarked: bool
    preview_url: str | None = None
    highlight_id: uuid.UUID | None = None


class SocialPublishRequest(ApiModel):
    platforms: list[Literal["youtube", "tiktok", "instagram"]] | None = None
    scheduled_at: datetime | None = None
    tiktok: TikTokPublishOptions | None = None


class SocialPublishResult(ApiModel):
    queued: int
    publication_ids: list[uuid.UUID]
    message: str


class SocialPublicationOut(ApiModel):
    id: uuid.UUID
    clip_id: uuid.UUID | None = None
    platform: str
    status: str
    title: str
    description: str = ""
    scheduled_at: datetime | None = None
    published_at: datetime | None = None
    external_url: str | None = None
    last_error: str | None = None
    has_remote_post: bool = False
    created_at: datetime


class SocialPublicationList(ApiModel):
    items: list[SocialPublicationOut]
    total: int = 0
    next_offset: int | None = None


class UpdateProfileRequest(ApiModel):
    display_name: Annotated[str | None, Field(max_length=120)] = None
    locale: Literal["fr", "en"] | None = None
    timezone: Annotated[str | None, Field(max_length=64)] = None

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str | None) -> str | None:
        if value is not None and value not in available_timezones():
            raise ValueError("Unknown IANA timezone")
        return value


class UpdateOrganizationRequest(ApiModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]


class NotificationOut(ApiModel):
    id: uuid.UUID
    kind: str
    severity: str
    title: str
    body: str
    data: dict[str, Any]
    created_at: datetime
    read_at: datetime | None


class NotificationList(ApiModel):
    items: list[NotificationOut]
    unread_count: int


class MarkReadRequest(ApiModel):
    notification_id: uuid.UUID | None = None


class ExportOut(ApiModel):
    id: uuid.UUID
    status: str
    size_bytes: int | None
    created_at: datetime
    expires_at: datetime | None


class ExportList(ApiModel):
    items: list[ExportOut]


# --- Billing -----------------------------------------------------------------


class PlanOut(ApiModel):
    code: str
    name: str
    description: str
    # Monthly price, tax included, in the smallest currency unit (cents).
    price_cents: int
    currency: str
    included_seconds: int
    max_clips_per_session: int | None
    max_concurrent_streams: int
    clip_retention_days: int | None
    features: list[str]
    purchasable: bool


class PlanList(ApiModel):
    items: list[PlanOut]
    vat_rate_percent: float


class QuotaOut(ApiModel):
    included_seconds: int
    consumed_seconds: int
    remaining_seconds: int
    used_ratio: float
    warning: bool
    exhausted: bool


class BillingOverview(ApiModel):
    plan: PlanOut
    status: str
    is_paid: bool
    current_period_start: datetime
    current_period_end: datetime
    cancel_at_period_end: bool
    payment_failed: bool
    quota: QuotaOut
    has_billing_account: bool
    can_manage: bool
    billing_available: bool
    billing_test_mode: bool


class CheckoutRequest(ApiModel):
    plan_code: Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[a-z0-9_]+$")]


# --- Back-office -------------------------------------------------------------


class AdminUserOut(ApiModel):
    id: uuid.UUID
    email: str
    display_name: str | None
    status: str
    platform_role: str
    email_verified: bool
    created_at: datetime
    last_login_at: datetime | None
    organization_id: uuid.UUID | None
    plan_code: str | None


class AdminUserList(ApiModel):
    items: list[AdminUserOut]
    next_cursor: uuid.UUID | None


class SuspendRequest(ApiModel):
    reason: Annotated[str, Field(min_length=3, max_length=500)]


class AdminAnalyticsTotals(ApiModel):
    users_total: int
    users_new: int
    users_new_previous: int
    paying_subscribers: int
    subscriptions_new: int
    subscriptions_new_previous: int
    mrr_cents: int
    lives_active: int
    lives_started: int
    lives_started_previous: int
    clips_total: int
    clips_created: int
    clips_created_previous: int
    exports_created: int
    exports_created_previous: int
    clip_downloads: int
    clip_downloads_previous: int


class AdminPlanBreakdown(ApiModel):
    plan_code: str
    plan_name: str
    price_cents: int
    currency: str
    subscribers: int
    mrr_cents: int


class AdminAnalyticsBucket(ApiModel):
    bucket_start: datetime
    users_new: int
    clips_created: int
    lives_started: int
    exports_created: int
    clip_downloads: int


class AdminAnalyticsOut(ApiModel):
    period: Literal["day", "week", "month", "year"]
    range_start: datetime
    range_end: datetime
    previous_range_start: datetime
    currency: str
    totals: AdminAnalyticsTotals
    plans: list[AdminPlanBreakdown]
    series: list[AdminAnalyticsBucket]


class AdminSubscriptionOut(ApiModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    owner_email: str | None
    plan_code: str
    plan_name: str
    price_cents: int
    currency: str
    status: str
    is_paid: bool
    current_period_start: datetime
    current_period_end: datetime
    cancel_at_period_end: bool
    payment_failed: bool
    created_at: datetime


class AdminSubscriptionSummary(ApiModel):
    mrr_cents: int
    currency: str
    paying_subscribers: int
    free_subscribers: int
    plans: list[AdminPlanBreakdown]


class AdminSubscriptionList(ApiModel):
    items: list[AdminSubscriptionOut]
    next_cursor: uuid.UUID | None
    summary: AdminSubscriptionSummary


class AdminCostCategoryOut(ApiModel):
    category: str
    cost_eur_cents: int
    cost_usd_cents: int


class AdminAccountCostOut(ApiModel):
    organization_id: uuid.UUID
    organization_name: str
    owner_email: str | None
    plan_code: str | None
    plan_name: str | None
    mrr_cents: int
    mrr_ex_vat_cents: int
    cost_eur_cents: int
    cost_usd_cents: int
    margin_eur_cents: int
    # cost / ex-VAT MRR in basis points (10_000 = cost equals revenue). Null when MRR is 0.
    cost_to_mrr_bps: int | None
    currency: str
    categories: list[AdminCostCategoryOut]


class AdminAccountCostSummary(ApiModel):
    mrr_cents: int
    mrr_ex_vat_cents: int
    attributed_cost_eur_cents: int
    attributed_cost_usd_cents: int
    unallocated_cost_eur_cents: int
    unallocated_cost_usd_cents: int
    total_cost_eur_cents: int
    total_cost_usd_cents: int
    margin_eur_cents: int
    paying_subscribers: int
    accounts: int
    accounts_over_mrr: int
    unallocated: list[AdminCostCategoryOut]


class AdminAccountCostList(ApiModel):
    range_start: datetime
    range_end: datetime
    currency: str
    pricing_version: str
    usd_per_eur: str
    vat_rate_percent: float
    is_estimate: bool
    summary: AdminAccountCostSummary
    items: list[AdminAccountCostOut]
    next_cursor: uuid.UUID | None


class AdminLiveOut(ApiModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    owner_email: str | None
    status: str
    end_reason: str | None
    protocol: str | None
    title: str | None
    started_at: datetime | None
    ended_at: datetime | None
    last_media_at: datetime | None
    media_duration_ms: int
    processed_ms: int
    clips_count: int
    created_at: datetime


class AdminLiveList(ApiModel):
    items: list[AdminLiveOut]
    next_cursor: uuid.UUID | None


class AdminLivePipelineEventOut(ApiModel):
    id: uuid.UUID
    occurred_at: datetime
    action: str
    outcome: str
    ip: str | None
    details: dict


class AdminLiveTaskOut(ApiModel):
    id: uuid.UUID
    kind: str
    status: str
    attempts: int
    last_error: str | None
    created_at: datetime
    payload: dict


class AdminLiveHighlightOut(ApiModel):
    id: uuid.UUID
    title: str
    score: float
    status: str
    start_ms: int
    end_ms: int
    created_at: datetime


class AdminLiveNodeOut(ApiModel):
    id: uuid.UUID
    name: str
    status: str
    public_hostname: str | None
    instance_id: str | None
    launch_error: str | None
    launched_at: datetime | None
    analysis_url: str | None = None
    analysis_health_url: str | None = None
    analysis_status_url: str | None = None


class AdminSpeechSpotOut(ApiModel):
    """Shared Whisper GPU spot (asr-shared). Platform-wide, not per-org."""

    status: str  # starting | ready | draining | terminated | lost | absent
    instance_id: str | None = None
    public_hostname: str | None = None
    error: str | None = None
    power: str | None = None
    launched_at: datetime | None = None
    # booting | downloading | loading | ready | error. Empty when no report yet.
    load_phase: str | None = None
    load_progress: int | None = None
    load_detail: str | None = None
    log: list[str] = Field(default_factory=list)


class AdminEdgeOut(ApiModel):
    """Shared MediaMTX edge (OBS front door). Configured host, not a DB node."""

    status: str  # ready | offline
    host: str | None = None
    rtmp_url: str | None = None


class AdminInfraOut(ApiModel):
    speech_spot: AdminSpeechSpotOut
    edge: AdminEdgeOut


class LivePlaybackOut(ApiModel):
    """Browser live preview metadata (HLS via dedicated agent; RTMP for VLC)."""

    status: str  # live | offline | starting
    session_id: uuid.UUID | None = None
    public_id: str | None = None
    title: str | None = None
    rtmp_url: str | None = None
    preview_available: bool = False
    message: str = ""
    stream_key_hint: str | None = None
    preview_token: str | None = None


class AdminLiveDetailOut(AdminLiveOut):
    error_code: str | None = None
    error_message: str | None = None
    ingest_node: AdminLiveNodeOut | None = None
    speech_spot: AdminSpeechSpotOut | None = None
    edge: AdminEdgeOut | None = None
    pipeline_log: list[AdminLivePipelineEventOut] = []
    tasks: list[AdminLiveTaskOut] = []
    highlights: list[AdminLiveHighlightOut] = []
    # User ingest path identity (OBS stream key = `{public_id}/{secret}`).
    stream_key_public_id: str | None = None
    stream_key_hint: str | None = None
    rtmp_url: str | None = None
    playback: LivePlaybackOut | None = None


class AdminClipOut(ApiModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    owner_email: str | None
    title: str
    status: str
    category: str
    score: float
    start_ms: int
    end_ms: int
    duration_ms: int
    is_favorite: bool
    stream_session_id: uuid.UUID | None
    created_at: datetime


class AdminClipList(ApiModel):
    items: list[AdminClipOut]
    next_cursor: uuid.UUID | None


class AdminExportOut(ApiModel):
    id: uuid.UUID
    kind: Literal["data_export", "clip_download"]
    organization_id: uuid.UUID
    organization_name: str
    owner_email: str | None
    status: str
    size_bytes: int | None
    clip_id: uuid.UUID | None
    clip_title: str | None
    created_at: datetime
    expires_at: datetime | None


class AdminExportList(ApiModel):
    items: list[AdminExportOut]
    next_cursor: uuid.UUID | None


# --- Ingest ------------------------------------------------------------------


class StreamKeyOut(ApiModel):
    public_id: str
    key_hint: str
    label: str
    status: str
    created_at: datetime
    last_used_at: datetime | None
    # Stable resolve API (always set). Use with stream_key to get the RTMP host.
    ingest_api_url: str
    # Dedicated instance RTMP URL — set when the org's spot is READY.
    rtmps_url: str | None
    srt_url: str | None
    # Clear OBS stream key — only present right after create/rotate.
    stream_key: str | None = None
    ingest_online: bool


class StreamKeyIssueRequest(ApiModel):
    label: Annotated[str, Field(default="", max_length=80)] = ""


class IngestSlotOut(ApiModel):
    """One live. Video is Streamlink (default) or RTMP; speech and loudness are shared.

    `channel` is a public handle or login (Twitch / YouTube / Kick / TikTok), not
    an OAuth connection. Twitch chat is probed when platform is twitch.
    """

    mode: Literal["rtmp", "watch"] = "watch"
    platform: Literal["twitch", "youtube", "kick", "tiktok"] = "twitch"
    channel: str = ""
    stream_url: str = ""
    channel_error: str = ""
    chat_error: str = ""
    # Platforms that receive a ready clip from this live. Empty means off.
    auto_publish: list[Literal["youtube", "tiktok", "instagram"]] = []


class IngestSlotIn(ApiModel):
    mode: Literal["rtmp", "watch"] = "watch"
    platform: Literal["twitch", "youtube", "kick", "tiktok"] = "twitch"
    channel: Annotated[str, Field(max_length=256)] = ""
    # Omitted when a URL save should keep the live's current choice.
    auto_publish: list[Literal["youtube", "tiktok", "instagram"]] | None = None


class SlotAutoPublishIn(ApiModel):
    platforms: list[Literal["youtube", "tiktok", "instagram"]] = []


class IngestSourceOut(ApiModel):
    """Configured lives (slots) plus the plan ceiling for adding more."""

    slot_count: int
    max_slots: int
    slots: list[IngestSlotOut]


class IngestSourceUpdate(ApiModel):
    slots: list[IngestSlotIn] = []
    # Older clients send a single live. Kept so a one-field form still saves.
    mode: Literal["rtmp", "watch"] = "watch"
    platform: Literal["twitch", "youtube", "kick", "tiktok"] = "twitch"
    channel: Annotated[str, Field(max_length=256)] = ""


class WatchSyncOut(ApiModel):
    """Result of a lightweight platform ping for saved Streamlink URLs."""

    live: bool | None = None
    status: str = "idle"
    message: str = ""


class IngestResolveRequest(ApiModel):
    # Full OBS stream key: `{public_id}/{secret}` (shown once at issue time).
    # Optional when the caller is authenticated — resolve uses their org.
    stream_key: Annotated[str | None, Field(default=None, min_length=16, max_length=256)] = None
    # Launch another spot when the current one already has a live.
    new_server: bool = False


class IngestResolveOut(ApiModel):
    status: str  # starting | ready | unavailable
    ingest_api_url: str
    rtmp_url: str | None = None
    analysis_url: str | None = None
    public_hostname: str | None = None
    message: str


class IngestRelayTargetOut(ApiModel):
    """Edge → dedicated push target (polled by the shared ingest node)."""

    status: str  # ready | disconnect
    rtmp_push_url: str | None = None
    message: str


class StreamSessionOut(ApiModel):
    id: uuid.UUID
    status: str
    end_reason: str | None
    protocol: str | None
    title: str | None
    started_at: datetime | None
    ended_at: datetime | None
    media_duration_ms: int
    processed_ms: int
    clips_count: int
    created_at: datetime


class StreamSessionList(ApiModel):
    items: list[StreamSessionOut]


class IngestAuthHookRequest(ApiModel):
    """MediaMTX auth webhook payload (subset we rely on).

    MediaMTX also sends token / id / userAgent — ignore unknowns so upgrades
    do not 422 and leave OBS stuck on « connecting ».
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    action: Annotated[str, Field(max_length=32)] = "publish"
    path: Annotated[str, Field(max_length=255)] = ""
    protocol: Annotated[str, Field(max_length=32)] = "rtmp"
    ip: Annotated[str | None, Field(max_length=64)] = None
    user: Annotated[str | None, Field(max_length=256)] = None
    password: Annotated[str | None, Field(max_length=512)] = None
    query: Annotated[str | None, Field(max_length=1024)] = None
    token: Annotated[str | None, Field(max_length=2048)] = None
    id: Annotated[str | None, Field(max_length=128)] = None
    userAgent: Annotated[str | None, Field(max_length=512)] = None


class IngestEventHookRequest(ApiModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    event: Annotated[str, Field(max_length=64)]
    path: Annotated[str, Field(max_length=255)] = ""
    protocol: Annotated[str, Field(max_length=32)] = "rtmp"
    ip: Annotated[str | None, Field(max_length=64)] = None
    # Optional processing tick from the ingest agent (milliseconds).
    processed_ms: int | None = Field(default=None, ge=1, le=3_600_000)
    # 5-minute HD segment uploaded to S3 by the on-box agent.
    storage_key: Annotated[str | None, Field(default=None, max_length=512)] = None
    sequence: int | None = Field(default=None, ge=0, le=10_000)
    size_bytes: int | None = Field(default=None, ge=0)


class IngestEventHookOut(ApiModel):
    """Ack for MediaMTX / agent event hooks.

    `stream_session_id` lets the on-box agent key S3 under a unique live folder.
    `stop` tells the spot to record and analyze nothing further.
    """

    message: str = "ok"
    stream_session_id: uuid.UUID | None = None
    stop: bool = False


class SegmentGateOut(ApiModel):
    """Whether the spot may cut another window, and for how many seconds."""

    stop: bool
    record_seconds: int = 0
    # Next free media_segments.sequence for this live. Spots that restarted
    # mid-session must adopt it or they reuse seg_0000.mp4 keys and get skipped.
    next_sequence: int | None = None


class AsrSpotOut(ApiModel):
    """Private URL of the shared Whisper spot. Empty while that spot is booting."""

    url: str = ""
    error: str = ""


class AsrStatusIn(ApiModel):
    """Progress report from the shared speech box. The hook secret is the auth."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    phase: str = Field(default="", max_length=32)
    progress: int | None = Field(default=None, ge=0, le=100)
    detail: str = Field(default="", max_length=300)
    fatal: bool = False
    lines: list[str] = Field(default_factory=list, max_length=80)


class SegmentAnalysisMomentIn(ApiModel):
    """One viral moment already extracted on the per-user EC2 spot."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    start_ms: int = Field(ge=0, le=300_000)
    end_ms: int = Field(ge=0, le=300_000)
    score: float = Field(ge=0, le=1)
    payoff: Annotated[str, Field(max_length=32)] = ""
    # awake | asleep. A sleeping streamer is dropped even if the game has a payoff.
    presence: Annotated[str, Field(max_length=32)] = ""
    peak_ms: int | None = Field(default=None, ge=0, le=300_000)
    title: Annotated[str, Field(max_length=200)] = "Moment fort"

    @field_validator("peak_ms", mode="before")
    @classmethod
    def _coerce_peak(cls, value: Any) -> int | None:
        # A bad peak must not fail the whole segment. Missing means the payoff
        # sits on start_ms and the analysis hook pulls the window back.
        if value is None or isinstance(value, bool):
            return None
        try:
            peak = int(value)
        except (TypeError, ValueError):
            return None
        if peak < 0 or peak > 300_000:
            return None
        return peak
    description: Annotated[str, Field(max_length=2000)] = ""
    hashtags: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list)
    category: Annotated[str, Field(max_length=32)] = "punchline"
    words: list[dict[str, Any]] = Field(default_factory=list)
    camera: dict[str, Any] = Field(default_factory=dict)
    triggers: list[str] = Field(default_factory=list)


class SegmentAnalysisHookRequest(ApiModel):
    """Persist result of on-box (:8080) analysis — no FFmpeg/ASR/Luna on the API."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    stream_session_id: uuid.UUID
    sequence: int = Field(ge=0, le=10_000)
    storage_key: Annotated[str, Field(min_length=1, max_length=512)]
    size_bytes: int = Field(default=0, ge=0)
    moments: list[SegmentAnalysisMomentIn] = Field(default_factory=list)
    transcript_text: Annotated[str, Field(max_length=100_000)] = ""
    transcript_words: list[dict[str, Any]] = Field(default_factory=list)
    frames: int = Field(default=0, ge=0, le=120)
    model: Annotated[str, Field(max_length=128)] = "global.openai.gpt-6-luna"
    provider: Annotated[str, Field(max_length=64)] = "bedrock"
    # On-box trace: model stop reason, raw JSON preview, drop counts.
    # The API keeps a bounded subset in the pipeline audit log.
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class SegmentAnalysisHookOut(ApiModel):
    message: str = "ok"
    moments: int = 0
    stream_session_id: uuid.UUID | None = None
