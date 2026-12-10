"""Sign-in and sign-up with Google."""

from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.context import AppContext
from app.core.config import Settings
from app.models.identity import User
from app.services import google_auth
from app.services.google_auth import GoogleProfile
from tests.helpers import API, PASSWORD, error_code, register


@pytest.fixture
def google_client(settings: Settings):
    previous = (settings.google_oauth_client_id, settings.google_oauth_client_secret)
    settings.google_oauth_client_id = "google-client"
    settings.google_oauth_client_secret = SecretStr("google-secret")
    yield
    settings.google_oauth_client_id, settings.google_oauth_client_secret = previous


def _state_from(authorize_url: str) -> str:
    return parse_qs(urlparse(authorize_url).query)["state"][0]


async def _start(
    client: httpx.AsyncClient, *, accept_terms: bool = True, next_path: str = "/highlights"
) -> str:
    response = await client.post(
        f"{API}/auth/google/start",
        json={"accept_terms": accept_terms, "next": next_path},
    )
    assert response.status_code == 200, response.text
    url = response.json()["authorize_url"]
    assert "client_id=google-client" in url
    assert "redirect_uri=http%3A%2F%2Fapp.test%2Fauth%2Fgoogle%2Fcallback" in url
    return _state_from(url)


def _profile(**overrides: object) -> GoogleProfile:
    values = {
        "sub": "google-sub-1",
        "email": "Google.User@Example.com",
        "email_verified": True,
        "name": "Ada Lovelace",
    }
    values.update(overrides)
    return GoogleProfile(**values)  # type: ignore[arg-type]


async def test_google_start_requires_credentials(client: httpx.AsyncClient) -> None:
    response = await client.post(f"{API}/auth/google/start", json={})
    assert response.status_code == 503
    assert error_code(response) == "google_oauth_unavailable"


async def test_google_signup_then_signin(
    client: httpx.AsyncClient,
    ctx: AppContext,
    google_client: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = await _start(client)

    async def exchange(_settings: Settings, code: str) -> GoogleProfile:
        assert code == "auth-code"
        return _profile()

    monkeypatch.setattr(google_auth, "exchange_google_code", exchange)
    created = await client.post(
        f"{API}/auth/google/callback", json={"code": "auth-code", "state": state}
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["created"] is True
    assert body["next_path"] == "/highlights"
    assert body["user"]["email"] == "google.user@example.com"
    assert body["user"]["email_verified"] is True
    assert body["user"]["has_password"] is False
    assert body["user"]["display_name"] == "Ada Lovelace"
    assert body["tokens"]["access_token"]

    async with ctx.db.system_tx() as session:
        user = (
            await session.execute(select(User).where(User.email == "google.user@example.com"))
        ).scalar_one()
    assert user.password_hash is None
    assert user.google_sub == "google-sub-1"
    assert user.email_verified_at is not None

    again = await client.post(
        f"{API}/auth/google/callback",
        json={"code": "auth-code", "state": await _start(client, accept_terms=False)},
    )
    assert again.status_code == 200, again.text
    assert again.json()["created"] is False
    assert again.json()["user"]["id"] == body["user"]["id"]

    password = await client.post(
        f"{API}/auth/login",
        json={"email": "google.user@example.com", "password": PASSWORD},
    )
    assert password.status_code == 401
    assert error_code(password) == "invalid_credentials"


async def test_google_links_existing_password_account(
    client: httpx.AsyncClient,
    ctx: AppContext,
    google_client: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account = await register(client)

    async def exchange(_settings: Settings, _code: str) -> GoogleProfile:
        return _profile(sub="google-sub-link", email=account.email, name="Ignored")

    monkeypatch.setattr(google_auth, "exchange_google_code", exchange)
    response = await client.post(
        f"{API}/auth/google/callback",
        json={"code": "auth-code", "state": await _start(client, accept_terms=False)},
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] is False
    assert response.json()["user"]["id"] == str(account.user_id)
    assert response.json()["user"]["has_password"] is True

    async with ctx.db.system_tx() as session:
        user = await session.get_one(User, account.user_id)
    assert user.google_sub == "google-sub-link"
    assert user.password_hash is not None

    login = await client.post(
        f"{API}/auth/login", json={"email": account.email, "password": PASSWORD}
    )
    assert login.status_code == 200


async def test_google_signup_requires_terms(
    client: httpx.AsyncClient, google_client: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def exchange(_settings: Settings, _code: str) -> GoogleProfile:
        return _profile(sub="google-sub-terms", email="new.google@example.com")

    monkeypatch.setattr(google_auth, "exchange_google_code", exchange)
    response = await client.post(
        f"{API}/auth/google/callback",
        json={"code": "auth-code", "state": await _start(client, accept_terms=False)},
    )
    assert response.status_code == 422
    assert error_code(response) == "terms_required"


async def test_google_rejects_unverified_email_and_bad_state(
    client: httpx.AsyncClient, google_client: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def exchange(_settings: Settings, _code: str) -> GoogleProfile:
        return _profile(email_verified=False)

    monkeypatch.setattr(google_auth, "exchange_google_code", exchange)
    unverified = await client.post(
        f"{API}/auth/google/callback",
        json={"code": "auth-code", "state": await _start(client)},
    )
    assert unverified.status_code == 422
    assert error_code(unverified) == "google_email_unverified"

    tampered = await client.post(
        f"{API}/auth/google/callback", json={"code": "auth-code", "state": "g.not-a-state.00"}
    )
    assert tampered.status_code == 400
    assert error_code(tampered) == "oauth_state_invalid"


async def test_google_state_drops_external_next(
    client: httpx.AsyncClient, google_client: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def exchange(_settings: Settings, _code: str) -> GoogleProfile:
        return _profile(sub="google-sub-next", email="next.google@example.com")

    monkeypatch.setattr(google_auth, "exchange_google_code", exchange)
    response = await client.post(
        f"{API}/auth/google/callback",
        json={
            "code": "auth-code",
            "state": await _start(client, next_path="https://evil.example/phish"),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["next_path"] == "/dashboard"


async def test_meta_reports_google_login(client: httpx.AsyncClient, google_client: None) -> None:
    body = (await client.get(f"{API}/meta")).json()
    assert body["capabilities"]["google_login"] is True
