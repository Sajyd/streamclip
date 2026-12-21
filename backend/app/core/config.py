"""Application settings, loaded from environment variables only.

No secret has a usable default: production refuses to start when a required
secret is missing or looks like a placeholder.
"""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "staging", "production"]
EmailTransport = Literal["none", "console", "smtp", "ses"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None, extra="ignore", case_sensitive=False, populate_by_name=True
    )

    environment: Environment = "local"
    app_name: str = "STREAMCLIP"
    # Public origin of the web application (links in e-mails, Stripe return URLs).
    public_app_url: str = "http://localhost:3000"
    log_level: str = "INFO"
    release: str = Field(default="dev", validation_alias="VERCEL_GIT_COMMIT_SHA")

    # --- Database -----------------------------------------------------------
    database_url: SecretStr
    # Direct (non-pooled) endpoint used by migrations. Defaults to database_url.
    database_migration_url: SecretStr | None = None
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_statement_timeout_ms: int = 15_000

    # --- Authentication -----------------------------------------------------
    # "kid:secret[,kid:secret...]". The first key signs; every key verifies,
    # which allows rotation without logging users out.
    jwt_signing_keys: SecretStr
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_days: int = 30
    session_max_age_days: int = 90
    refresh_reuse_grace_seconds: int = 20
    email_verification_ttl_hours: int = 48
    password_reset_ttl_minutes: int = 60
    # Minimum duration of the "forgot password" answer, so that its timing does
    # not reveal whether an address has an account.
    password_reset_response_floor_seconds: float = 1.0
    terms_version: str = "2026-11-16"
    registration_open: bool = True
    # Sign-in with Google. Falls back to the YouTube OAuth client when unset,
    # so one Google Cloud client can serve both (add the login redirect URI).
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: SecretStr | None = None
    google_oauth_redirect_url: str | None = None
    # Shared secret proving a request comes from our own web front-end (BFF),
    # which is then trusted to forward the end user's IP address.
    bff_shared_secret: SecretStr | None = None

    # --- E-mail -------------------------------------------------------------
    email_transport: EmailTransport = "none"
    email_from: str = "STREAMCLIP <no-reply@localhost>"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = False
    ses_region: str | None = None

    # --- Stripe -------------------------------------------------------------
    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None

    # --- Social OAuth (YouTube / TikTok / Instagram) -------------------------
    social_oauth_redirect_url: str | None = None
    social_google_client_id: str | None = None
    social_google_client_secret: SecretStr | None = None
    # Not sent on videos.insert. Mixing this key with the OAuth token 400s when
    # they belong to different Google Cloud projects.
    social_youtube_api_key: SecretStr | None = None
    social_tiktok_client_key: str | None = None
    social_tiktok_client_secret: SecretStr | None = None
    # Instagram Login has its own credentials within a Meta app.
    social_instagram_app_id: str | None = None
    social_instagram_app_secret: SecretStr | None = None
    social_meta_app_id: str | None = None
    social_meta_app_secret: SecretStr | None = None
    social_instagram_webhook_verify_token: SecretStr | None = None

    # --- Object storage (S3) ------------------------------------------------
    # Custom names: Vercel reserves the AWS_* variables for its own runtime.
    s3_bucket: str | None = None
    s3_region: str | None = None
    # Bootstrap keys (iamuser2): used ONLY to call sts:AssumeRole.
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_endpoint_url: str | None = None
    data_export_ttl_days: int = 7

    # --- AWS AssumeRole (all service calls use the role, not the bootstrap key)
    aws_role_arn: str | None = None
    aws_role_session_name: str = "streamclip-api"
    aws_role_duration_seconds: int = 3600

    # --- Ingest (edge RTMP + per-org dedicated compute spots) ---------------
    # OBS: one stable URL (INGEST_RTMPS_URL / rtmp://INGEST_PUBLIC_HOST:1935/live)
    # + stream key. Edge MediaMTX auths via API, then relays to the org's
    # dedicated t4g.medium spot which runs the 5-min analysis loop.
    ingest_hook_secret: SecretStr | None = None
    ingest_api_auth_url: str | None = None
    ingest_api_event_url: str | None = None
    # Dedicated compute spots (launched per org when they go live).
    ingest_ec2_ami_id: str | None = None
    ingest_ec2_subnet_id: str | None = None
    ingest_ec2_security_group_id: str | None = None
    ingest_ec2_instance_profile: str | None = None
    ingest_ec2_instance_type: str = "t4g.medium"
    ingest_ec2_region: str | None = None
    ingest_srt_url: str | None = None
    # Shared edge host shown to every user in OBS (required for ingest_online).
    ingest_public_host: str | None = None
    ingest_rtmps_url: str | None = None

    # --- ASR / transcription ------------------------------------------------
    # On the ingest spot: whisper (shared g4dn.xlarge spot in Paris, word times) | none.
    # When the shared GPU is cold/capacity-missed, the analysis spot falls
    # back to Amazon Transcribe on the segment already in S3 (word timings).
    asr_provider: str = "whisper"
    asr_api_key: SecretStr | None = None
    asr_base_url: str = ""
    asr_model: str = "Systran/faster-whisper-large-v3-turbo"
    # Shared by every live. Paris (eu-west-3) spot. Stopped after 15 minutes
    # with no media so the model stays on the volume. Ingest stays in Stockholm
    # and reaches this box on its public address.
    asr_instance_type: str = "g4dn.xlarge"

    # --- Bedrock multimodal (OpenAI GPT-6 Luna) -----------------------------
    # One regional endpoint covers eu-north-1a, eu-north-1b and eu-north-1c.
    # An AZ suffix in BEDROCK_REGION is accepted and mapped back to the region.
    # On-demand Luna in Stockholm is the global inference profile.
    bedrock_region: str | None = "eu-north-1"
    bedrock_model: str = "global.openai.gpt-6-luna"
    # Length of each recorded HD segment on the ingest instance (seconds).
    segment_duration_sec: int = 300

    # --- Remotion -----------------------------------------------------------
    # Lambda render in eu-north-1. The function name is bound to Remotion 4.0.314
    # at 2048 MB RAM and 2048 MB disk (a segment is about 200 MB).
    # The secret signs the webhook Remotion sends when the MP4 is ready.
    remotion_render_url: str | None = None
    remotion_render_secret: SecretStr | None = None
    remotion_serve_url: str | None = (
        "https://remotionlambda-eunorth1-r576im5dr8.s3.eu-north-1.amazonaws.com"
        "/sites/viral-highlight/index.html"
    )
    remotion_function_name: str | None = (
        "remotion-render-4-0-314-mem2048mb-disk2048mb-900sec"
    )
    remotion_aws_region: str = "eu-north-1"

    # --- Operations ---------------------------------------------------------
    cron_secret: SecretStr | None = None
    max_request_body_bytes: int = 1_048_576
    vat_rate_percent: float = 20.0
    # Comma-separated e-mails promoted to platform admin on each auth
    # (idempotent). Override with PLATFORM_ADMIN_EMAILS.
    platform_admin_emails: str = "sajydmounib@gmail.com"

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def email_enabled(self) -> bool:
        return self.email_transport != "none"

    @property
    def billing_enabled(self) -> bool:
        return self.stripe_secret_key is not None

    @property
    def stripe_livemode(self) -> bool | None:
        if self.stripe_secret_key is None:
            return None
        key = self.stripe_secret_key.get_secret_value()
        return key.startswith(("sk_live_", "rk_live_"))

    @property
    def storage_enabled(self) -> bool:
        has_bootstrap = (
            self.s3_access_key_id is not None and self.s3_secret_access_key is not None
        )
        return bool(self.s3_bucket and self.s3_region and has_bootstrap)

    @property
    def ingest_launcher_configured(self) -> bool:
        return bool(
            self.ingest_ec2_ami_id
            and self.ingest_ec2_subnet_id
            and self.ingest_ec2_security_group_id
        )

    @property
    def edge_rtmp_url(self) -> str | None:
        """Stable OBS server URL (same for every org).

        Prefer INGEST_RTMPS_URL. Otherwise build from INGEST_PUBLIC_HOST:
        bare IPs keep :1935; hostnames omit the port (RTMP default is 1935),
        e.g. rtmp://rtmp.streamclip.fr/live.
        """
        explicit = (self.ingest_rtmps_url or "").strip()
        if explicit:
            return explicit
        host = (self.ingest_public_host or "").strip()
        if not host:
            return None
        # Hostname → clean OBS URL; raw IP → keep explicit port.
        if any(c.isalpha() for c in host):
            return f"rtmp://{host}/live"
        return f"rtmp://{host}:1935/live"

    @property
    def ingest_online(self) -> bool:
        """True when OBS has a stable edge RTMP URL to connect to."""
        return bool(self.edge_rtmp_url)

    def google_oauth_credentials(self) -> tuple[str, str] | None:
        client_id = (self.google_oauth_client_id or self.social_google_client_id or "").strip()
        secret_obj = self.google_oauth_client_secret or self.social_google_client_secret
        secret = secret_obj.get_secret_value().strip() if secret_obj else ""
        if client_id and secret:
            return client_id, secret
        return None

    def google_oauth_redirect_uri(self) -> str:
        explicit = (self.google_oauth_redirect_url or "").strip()
        if explicit:
            return explicit
        return f"{self.public_app_url.rstrip('/')}/auth/google/callback"

    def jwt_keyring(self) -> dict[str, str]:
        keyring: dict[str, str] = {}
        for item in self.jwt_signing_keys.get_secret_value().split(","):
            kid, sep, secret = item.strip().partition(":")
            if not sep or not kid or not secret:
                raise ValueError("JWT_SIGNING_KEYS must look like 'kid:secret[,kid:secret]'")
            keyring[kid] = secret
        return keyring

    @model_validator(mode="after")
    def _validate(self) -> Self:
        keyring = self.jwt_keyring()
        if self.environment in ("staging", "production"):
            problems = []
            if any(len(secret) < 43 for secret in keyring.values()):
                problems.append("JWT_SIGNING_KEYS secrets must be at least 32 random bytes")
            if not self.public_app_url.startswith("https://"):
                problems.append("PUBLIC_APP_URL must use https")
            if self.email_transport == "console":
                problems.append("EMAIL_TRANSPORT=console would write secrets to logs")
            if self.bff_shared_secret is None:
                problems.append("BFF_SHARED_SECRET is required")
            if self.cron_secret is None:
                problems.append("CRON_SECRET is required")
            if self.stripe_secret_key is not None and self.stripe_webhook_secret is None:
                problems.append("STRIPE_WEBHOOK_SECRET is required when Stripe is enabled")
            if problems:
                raise ValueError("Invalid production configuration: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
