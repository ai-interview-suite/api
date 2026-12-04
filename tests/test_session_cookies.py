from datetime import datetime, timedelta, timezone

from httpx import AsyncClient
from jose import jwt
from sqlalchemy import update

from app.config import settings
from app.models.refresh_token import RefreshTokenModel
from tests.test_auth_api import disable_user, login, register

EMAIL = "session@example.com"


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


async def test_login_sets_httponly_session_cookies(anonymous_client):
    await register(anonymous_client, EMAIL)
    response = await login(anonymous_client, EMAIL)

    set_cookies = response.headers.get_list("set-cookie")
    names = {header.split("=", 1)[0] for header in set_cookies}

    assert names == {"access_token", "refresh_token"}

    for header in set_cookies:
        assert "HttpOnly" in header
        assert "Secure" in header
        assert "SameSite=lax" in header
        assert "Path=/" in header


async def test_token_without_access_type_is_rejected(anonymous_client):
    await sign_in(anonymous_client)
    user_id = (await anonymous_client.get("/auth/me")).json()["id"]
    anonymous_client.cookies.clear()

    # Correctly signed, but not an access token.
    token = jwt.encode(
        {
            "sub": user_id,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )

    response = await anonymous_client.get(
        "/auth/me",
        headers={"Cookie": f"access_token={token}"},
    )

    assert response.status_code == 401


async def test_refresh_rotates_the_refresh_token(anonymous_client):
    old_token = await sign_in(anonymous_client)

    response = await anonymous_client.post("/auth/refresh")

    assert response.status_code == 204

    new_token = anonymous_client.cookies["refresh_token"]

    assert new_token != old_token
    assert (await anonymous_client.get("/auth/me")).status_code == 200

    # The new token keeps working.
    assert (await refresh_with(anonymous_client, new_token)).status_code == 204


async def test_refresh_within_grace_period_is_superseded(anonymous_client):
    old_token = await sign_in(anonymous_client)
    await anonymous_client.post("/auth/refresh")
    new_token = anonymous_client.cookies["refresh_token"]

    # A second tab still sending the old token a moment later.
    response = await refresh_with(anonymous_client, old_token)

    assert response.status_code == 401
    assert response.json()["code"] == "refresh_superseded"
    assert "set-cookie" not in response.headers

    # The session is not ended.
    assert (await refresh_with(anonymous_client, new_token)).status_code == 204


async def test_reused_refresh_token_ends_all_sessions(
    anonymous_client,
    monkeypatch,
):
    monkeypatch.setattr(settings, "refresh_reuse_grace_seconds", 0)

    old_token = await sign_in(anonymous_client)
    await anonymous_client.post("/auth/refresh")
    new_token = anonymous_client.cookies["refresh_token"]

    response = await refresh_with(anonymous_client, old_token)

    assert response.status_code == 401
    assert response.json()["code"] == "refresh_reused"

    # The token issued by the legitimate refresh is revoked too.
    response = await refresh_with(anonymous_client, new_token)

    assert response.status_code == 401


async def test_refresh_without_cookie_is_401(anonymous_client):
    response = await anonymous_client.post("/auth/refresh")

    assert response.status_code == 401
    assert response.json()["code"] == "session_invalid"


async def test_expired_refresh_token_is_rejected(anonymous_client, test_session):
    token = await sign_in(anonymous_client)

    await test_session.execute(
        update(RefreshTokenModel).values(
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)
        )
    )
    await test_session.commit()

    response = await refresh_with(anonymous_client, token)

    assert response.status_code == 401
    assert response.json()["code"] == "session_invalid"


async def test_disabled_user_cannot_refresh(anonymous_client, test_session):
    token = await sign_in(anonymous_client)
    await disable_user(test_session, EMAIL)

    response = await refresh_with(anonymous_client, token)

    assert response.status_code == 401
    assert response.json()["code"] == "session_invalid"


async def test_logout_clears_cookies_and_revokes_token(anonymous_client):
    token = await sign_in(anonymous_client)

    response = await anonymous_client.post("/auth/logout")

    assert response.status_code == 204

    cleared = {
        header.split("=", 1)[0]
        for header in response.headers.get_list("set-cookie")
    }
    assert cleared == {"access_token", "refresh_token"}

    assert (await anonymous_client.get("/auth/me")).status_code == 401
    assert (await refresh_with(anonymous_client, token)).status_code == 401
