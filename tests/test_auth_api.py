from sqlalchemy import update

from app.models.user import UserModel, UserStatus


async def register(client, email, password="strong-password"):
    return await client.post(
        "/auth/register",
        json={
            "email": email,
            "password": password,
        },
    )


async def login(client, email, password="strong-password"):
    return await client.post(
        "/auth/login",
        json={
            "email": email,
            "password": password,
        },
    )


async def test_register_user(anonymous_client):

    response = await register(
        anonymous_client,
        "newuser@example.com",
    )

    assert response.status_code == 201

    data = response.json()

    assert "id" in data
    assert data["email"] == "newuser@example.com"
    assert "password" not in data
    assert "password_hash" not in data


async def test_duplicate_email_is_rejected(anonymous_client):

    email = "duplicate@example.com"

    first_response = await register(anonymous_client, email)

    assert first_response.status_code == 201

    second_response = await register(
        anonymous_client,
        email,
        "another-password",
    )

    assert second_response.status_code == 409


async def test_login_success(anonymous_client):

    email = "login@example.com"

    await register(anonymous_client, email)

    response = await login(anonymous_client, email)

    assert response.status_code == 200

    data = response.json()

    # The body is the user; the tokens are only in the httpOnly cookies.
    assert data["email"] == email
    assert "access_token" not in data
    assert "access_token" in anonymous_client.cookies
    assert "refresh_token" in anonymous_client.cookies


async def test_login_wrong_password(anonymous_client):

    email = "wrong-password@example.com"

    await register(anonymous_client, email, "correct-password")

    response = await login(anonymous_client, email, "wrong-password")

    assert response.status_code == 401

    assert response.json()["detail"] == (
        "Invalid email or password."
    )


async def test_login_unknown_email(anonymous_client):

    response = await login(
        anonymous_client,
        "does-not-exist@example.com",
        "some-password",
    )

    assert response.status_code == 401

    assert response.json()["detail"] == (
        "Invalid email or password."
    )


async def test_me_requires_authentication(anonymous_client):

    response = await anonymous_client.get("/auth/me")

    assert response.status_code == 401


async def test_me_after_login(anonymous_client):

    email = "me@example.com"

    await register(anonymous_client, email)
    await login(anonymous_client, email)

    # The client sends the session cookies set by login.
    response = await anonymous_client.get("/auth/me")

    assert response.status_code == 200
    assert response.json()["email"] == email


async def test_me_with_invalid_token(anonymous_client):

    response = await anonymous_client.get(
        "/auth/me",
        headers={"Cookie": "access_token=invalid-token"},
    )

    assert response.status_code == 401


async def test_bearer_header_is_not_accepted(anonymous_client):

    email = "bearer@example.com"

    await register(anonymous_client, email)
    await login(anonymous_client, email)

    token = anonymous_client.cookies["access_token"]
    anonymous_client.cookies.clear()

    # Only the cookie authenticates; a valid token in a header does not.
    response = await anonymous_client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


async def disable_user(session, email):
    await session.execute(
        update(UserModel)
        .where(UserModel.email == email)
        .values(status=UserStatus.DISABLED)
    )
    await session.commit()


async def test_disabled_user_cannot_log_in(anonymous_client, test_session):

    email = "disabled@example.com"

    await register(anonymous_client, email)
    await disable_user(test_session, email)

    response = await login(anonymous_client, email)

    assert response.status_code == 403
    assert response.json()["detail"] == "Account is disabled."


async def test_disabled_user_token_is_rejected(anonymous_client, test_session):

    email = "disabled-later@example.com"

    await register(anonymous_client, email)
    await login(anonymous_client, email)

    await disable_user(test_session, email)

    response = await anonymous_client.get("/auth/me")

    assert response.status_code == 403


async def test_login_email_is_case_insensitive(anonymous_client):

    await register(anonymous_client, "Mixed.Case@example.com")

    response = await login(anonymous_client, "mixed.case@EXAMPLE.com")

    assert response.status_code == 200
