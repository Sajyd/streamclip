"""Sign-in and sign-up with Google.

The browser never sees the client secret. The web app asks the API for an
authorize URL, Google redirects back to the web app, and the web app posts
the code here. A signed `state` carries the terms choice and the post-login
path so those cannot be swapped in transit.
"""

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
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.context import AppContext
from app.core.config import Settings
from app.core.errors import AppError, ConflictError, PermissionDeniedError, ServiceUnavailableError
from app.models.enums import UserStatus
from app.models.identity import Membership, User
from app.security import rate_limit as limits
from app.services.audit import RequestMeta, audit
from app.services.auth import (
    TokenPair,
    _insert_account,
    _is_unique_violation,
    _open_session,
    normalize_email,
)

GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_CODE_EXCHANGE = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
_STATE_TTL = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class GoogleProfile:
    sub: str
    email: str
    email_verified: bool
    name: str | None


@dataclass(frozen=True, slots=True)
class GoogleSignIn:
    user: User
    tokens: TokenPair
    next_path: str
    created: bool


def _signing_secret(settings: Settings) -> bytes:
    return next(iter(settings.jwt_keyring().values())).encode("utf-8")


def _safe_next(value: str | None) -> str:
    if (
        not value
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or ":" in value
        or "%" in value
    ):
        return "/dashboard"
    return value


def _credentials(settings: Settings) -> tuple[str, str]:
    creds = settings.google_oauth_credentials()
    if creds is None:
        raise ServiceUnavailableError(
            "La connexion Google n'est pas configurée.",
            code="google_oauth_unavailable",
        )
    return creds


def _seal_state(settings: Settings, *, accept_terms: bool, next_path: str) -> str:
    payload = {
        "exp": int((datetime.now(UTC) + _STATE_TTL).timestamp()),
        "nonce": secrets.token_urlsafe(16),
        "accept_terms": accept_terms,
        "next": next_path,
    }
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    sig = hmac.new(_signing_secret(settings), body.encode(), hashlib.sha256).hexdigest()
    return f"g.{body}.{sig}"


def _open_state(settings: Settings, state: str) -> dict[str, Any]:
    try:
        prefix, body, sig = state.split(".", 2)
        if prefix != "g":
            raise ValueError("prefix")
        expect = hmac.new(_signing_secret(settings), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expect):
            raise ValueError("sig")
        decoded = json.loads(base64.urlsafe_b64decode(body.encode()))
        if not isinstance(decoded, dict):
            raise ValueError("shape")
        payload: dict[str, Any] = decoded
        if int(payload["exp"]) < int(datetime.now(UTC).timestamp()):
            raise ValueError("exp")
        return payload
    except Exception as exc:
        raise AppError(
            "Session Google invalide ou expirée. Recommencez.",
            code="oauth_state_invalid",
            status_code=400,
        ) from exc


def start_google_oauth(settings: Settings, *, accept_terms: bool, next_path: str | None) -> str:
    client_id, _secret = _credentials(settings)
    destination = _safe_next(next_path)
    state = _seal_state(settings, accept_terms=accept_terms, next_path=destination)
    return f"{GOOGLE_AUTH}?" + urlencode(
        {
            "client_id": client_id,
            "redirect_uri": settings.google_oauth_redirect_uri(),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
        }
    )


async def exchange_google_code(settings: Settings, code: str) -> GoogleProfile:
    client_id, client_secret = _credentials(settings)
    async with httpx.AsyncClient(timeout=15) as client:
        token_response = await client.post(
            GOOGLE_CODE_EXCHANGE,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": settings.google_oauth_redirect_uri(),
                "grant_type": "authorization_code",
            },
        )
        if token_response.status_code != 200:
            raise AppError(
                "Google a refusé cette connexion. Recommencez.",
                code="oauth_exchange_failed",
                status_code=400,
            )
        access_token = token_response.json().get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise AppError(
                "Google a refusé cette connexion. Recommencez.",
                code="oauth_exchange_failed",
                status_code=400,
            )
        info = await client.get(
            GOOGLE_USERINFO, headers={"Authorization": f"Bearer {access_token}"}
        )
    if info.status_code != 200:
        raise AppError(
            "Google n'a pas renvoyé de profil. Recommencez.",
            code="oauth_exchange_failed",
            status_code=400,
        )
    body = info.json()
    sub = body.get("sub")
    email = body.get("email")
    if not isinstance(sub, str) or not sub or not isinstance(email, str) or not email:
        raise AppError(
            "Google n'a pas renvoyé d'adresse e-mail. Autorisez l'accès à l'e-mail.",
            code="google_email_missing",
            status_code=400,
        )
    name = body.get("name")
    return GoogleProfile(
        sub=sub[:255],
        email=email,
        email_verified=body.get("email_verified") is True,
        name=name.strip()[:120] if isinstance(name, str) and name.strip() else None,
    )


def _reject_inactive(user: User) -> None:
    if user.status is UserStatus.SUSPENDED:
        raise PermissionDeniedError(
            "Ce compte est suspendu. Contactez le support.", code="account_suspended"
        )
    if user.status is not UserStatus.ACTIVE:
        raise PermissionDeniedError("Ce compte n'est plus actif.", code="account_inactive")


async def _organization_id(session: AsyncSession, user_id: uuid.UUID) -> uuid.UUID:
    organization_id = (
        await session.execute(
            select(Membership.organization_id)
            .where(Membership.user_id == user_id)
            .order_by(Membership.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()
    if organization_id is None:
        raise PermissionDeniedError(
            "Ce compte n'est rattaché à aucun espace.", code="no_organization"
        )
    return organization_id


async def complete_google_oauth(
    ctx: AppContext, *, code: str, state: str, meta: RequestMeta
) -> GoogleSignIn:
    await ctx.rate_limiter.check(limits.LOGIN_PER_IP, meta.ip)
    payload = _open_state(ctx.settings, state)
    accept_terms = payload.get("accept_terms") is True
    next_path = _safe_next(payload.get("next") if isinstance(payload.get("next"), str) else None)
    profile = await exchange_google_code(ctx.settings, code)
    if not profile.email_verified:
        raise AppError(
            "Google n'a pas confirmé cette adresse e-mail.",
            code="google_email_unverified",
            status_code=422,
        )
    email = normalize_email(profile.email)
    now = datetime.now(UTC)

    async with ctx.db.system_tx() as session:
        user = (
            await session.execute(select(User).where(User.google_sub == profile.sub))
        ).scalar_one_or_none()
        if user is None:
            user = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one_or_none()

    if user is None:
        if not accept_terms:
            raise AppError(
                "Acceptez les conditions d'utilisation pour créer un compte.",
                code="terms_required",
                status_code=422,
            )
        if not ctx.settings.registration_open:
            raise PermissionDeniedError(
                "Les inscriptions sont momentanément fermées.", code="registration_closed"
            )
        await ctx.rate_limiter.check(limits.REGISTER_PER_IP, meta.ip)
        try:
            async with ctx.db.system_tx() as session:
                # Lost the race with a parallel sign-up: sign that account in.
                user = (
                    await session.execute(select(User).where(User.google_sub == profile.sub))
                ).scalar_one_or_none() or (
                    await session.execute(select(User).where(User.email == email))
                ).scalar_one_or_none()
                if user is None:
                    created_user, _org, tokens = await _insert_account(
                        ctx,
                        session,
                        email=email,
                        password_hash=None,
                        display_name=profile.name,
                        marketing_opt_in=False,
                        now=now,
                        email_verified_at=now,
                        google_sub=profile.sub,
                        meta=meta,
                        audit_action="auth.register",
                    )
                    return GoogleSignIn(
                        user=created_user, tokens=tokens, next_path=next_path, created=True
                    )
        except IntegrityError as exc:
            if not (
                _is_unique_violation(exc, "uq_users_email")
                or _is_unique_violation(exc, "uq_users_google_sub")
            ):
                raise
            async with ctx.db.system_tx() as session:
                user = (
                    await session.execute(select(User).where(User.google_sub == profile.sub))
                ).scalar_one_or_none() or (
                    await session.execute(select(User).where(User.email == email))
                ).scalar_one_or_none()
            if user is None:
                raise ConflictError(
                    "Un compte existe déjà avec cette adresse e-mail.",
                    code="email_already_registered",
                ) from exc

    if user is None:
        raise ConflictError(
            "Un compte existe déjà avec cette adresse e-mail.",
            code="email_already_registered",
        )
    _reject_inactive(user)
    async with ctx.db.system_tx() as session:
        current = await session.get_one(User, user.id, with_for_update=True)
        _reject_inactive(current)
        linked = False
        if current.google_sub is None:
            current.google_sub = profile.sub
            linked = True
        elif current.google_sub != profile.sub:
            raise ConflictError(
                "Cette adresse est déjà liée à un autre compte Google.",
                code="google_account_mismatch",
            )
        if current.email_verified_at is None:
            current.email_verified_at = now
        current.last_login_at = now
        organization_id = await _organization_id(session, current.id)
        tokens = await _open_session(
            ctx, session, user_id=current.id, organization_id=organization_id, meta=meta, now=now
        )
        audit(
            session,
            "auth.google_link" if linked else "auth.login",
            meta=meta,
            actor_user_id=current.id,
            organization_id=organization_id,
            target_type="session",
            target_id=tokens.session_id,
            details={"provider": "google"} if not linked else None,
        )
        signed_in = current
    return GoogleSignIn(user=signed_in, tokens=tokens, next_path=next_path, created=False)
