from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlalchemy import update

from app.config import settings
from app.database import get_db
from app.main import app
from app.models.refresh_token import RefreshTokenModel
from tests.conftest import override_get_db
from tests.test_auth_api import disable_user, login, register

EMAIL = "session@example.com"


@pytest_asyncio.fixture
async def cookie_client(test_db) -> AsyncGenerator[AsyncClient, None]:
    """Client that keeps cookies like a browser (https, as they are Secure)."""
    app.dependency_overrides[get_db] = override_get_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="https://test",
        ) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


async def sign_in(client: AsyncClient) -> str:
    """Register and log in; returns the refresh token cookie value."""
    await register(client, EMAIL)
    response = await login(client, EMAIL)

    assert response.status_code == 200

    return client.cookies["refresh_token"]


async def refresh_with(client: AsyncClient, refresh_token: str):
    """Call /auth/refresh with a specific refresh token cookie."""
    return await client.post(
        "/auth/refresh",
        headers={"Cookie": f"refresh_token={refresh_token}"},
    )


async def test_login_sets_httponly_session_cookies(cookie_client):
    await register(cookie_client, EMAIL)
    response = await login(cookie_client, EMAIL)

    set_cookies = response.headers.get_list("set-cookie")
    names = {header.split("=", 1)[0] for header in set_cookies}

    assert names == {"access_token", "refresh_token"}

    for header in set_cookies:
        assert "HttpOnly" in header
        assert "Secure" in header
        assert "SameSite=lax" in header
        assert "Path=/" in header

    # Still returned in the body for API clients.
    assert "access_token" in response.json()


async def test_me_works_with_cookie_only(cookie_client):
    await sign_in(cookie_client)

    response = await cookie_client.get("/auth/me")

    assert response.status_code == 200
    assert response.json()["email"] == EMAIL


async def test_me_without_cookie_or_header_is_401(cookie_client):
    response = await cookie_client.get("/auth/me")

    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated."


async def test_token_without_access_type_is_rejected(cookie_client):
    await sign_in(cookie_client)
    user_id = (await cookie_client.get("/auth/me")).json()["id"]
    cookie_client.cookies.clear()

    # Correctly signed, but not an access token.
    token = jwt.encode(
        {
            "sub": user_id,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )

    response = await cookie_client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


async def test_refresh_rotates_the_refresh_token(cookie_client):
    old_token = await sign_in(cookie_client)

    response = await cookie_client.post("/auth/refresh")

    assert response.status_code == 204

    new_token = cookie_client.cookies["refresh_token"]

    assert new_token != old_token
    assert (await cookie_client.get("/auth/me")).status_code == 200

    # The new token keeps working.
    assert (await refresh_with(cookie_client, new_token)).status_code == 204


async def test_refresh_within_grace_period_is_superseded(cookie_client):
    old_token = await sign_in(cookie_client)
    await cookie_client.post("/auth/refresh")
    new_token = cookie_client.cookies["refresh_token"]

    # A second tab still sending the old token a moment later.
    response = await refresh_with(cookie_client, old_token)

    assert response.status_code == 401
    assert response.json()["code"] == "refresh_superseded"
    assert "set-cookie" not in response.headers

    # The session is not ended.
    assert (await refresh_with(cookie_client, new_token)).status_code == 204


async def test_reused_refresh_token_ends_all_sessions(
    cookie_client,
    monkeypatch,
):
    monkeypatch.setattr(settings, "refresh_reuse_grace_seconds", 0)

    old_token = await sign_in(cookie_client)
    await cookie_client.post("/auth/refresh")
    new_token = cookie_client.cookies["refresh_token"]

    response = await refresh_with(cookie_client, old_token)

    assert response.status_code == 401
    assert response.json()["code"] == "refresh_reused"

    # The token issued by the legitimate refresh is revoked too.
    response = await refresh_with(cookie_client, new_token)

    assert response.status_code == 401


async def test_refresh_without_cookie_is_401(cookie_client):
    response = await cookie_client.post("/auth/refresh")

    assert response.status_code == 401
    assert response.json()["code"] == "session_invalid"


async def test_expired_refresh_token_is_rejected(cookie_client, test_session):
    token = await sign_in(cookie_client)

    await test_session.execute(
        update(RefreshTokenModel).values(
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)
        )
    )
    await test_session.commit()

    response = await refresh_with(cookie_client, token)

    assert response.status_code == 401
    assert response.json()["code"] == "session_invalid"


async def test_disabled_user_cannot_refresh(cookie_client, test_session):
    token = await sign_in(cookie_client)
    await disable_user(test_session, EMAIL)

    response = await refresh_with(cookie_client, token)

    assert response.status_code == 401
    assert response.json()["code"] == "session_invalid"


async def test_logout_clears_cookies_and_revokes_token(cookie_client):
    token = await sign_in(cookie_client)

    response = await cookie_client.post("/auth/logout")

    assert response.status_code == 204

    cleared = {
        header.split("=", 1)[0]
        for header in response.headers.get_list("set-cookie")
    }
    assert cleared == {"access_token", "refresh_token"}

    assert (await cookie_client.get("/auth/me")).status_code == 401
    assert (await refresh_with(cookie_client, token)).status_code == 401
