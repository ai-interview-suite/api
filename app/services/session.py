"""
Browser sessions: a short-lived access token (JWT) and a rotating refresh
token, both kept in httpOnly cookies.

| Cookie          | Lifetime                    |
| --------------- | --------------------------- |
| `access_token`  | ACCESS_TOKEN_EXPIRE_MINUTES |
| `refresh_token` | REFRESH_TOKEN_EXPIRE_DAYS   |
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.user import UserStatus
from app.repositories.refresh_token_repository import (
    create_refresh_token,
    get_refresh_token_by_hash,
    revoke_all_user_tokens,
    rotate_refresh_token,
)
from app.repositories.user_repository import get_user_by_id
from app.services.auth import create_access_token

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"


@dataclass
class SessionTokens:
    access_token: str
    refresh_token: str


class SessionError(Exception):
    """A refresh that failed. `code` tells the front what happened."""

    def __init__(self, code: str, detail: str, clear_cookies: bool):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.clear_cookies = clear_cookies


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _refresh_expiry() -> datetime:
    return _now() + timedelta(days=settings.refresh_token_expire_days)


async def start_session(db: AsyncSession, user_id: UUID) -> SessionTokens:
    """Create a new refresh token for a user who just signed in."""
    refresh_token = secrets.token_urlsafe(32)

    await create_refresh_token(
        db,
        user_id=user_id,
        token_hash=hash_token(refresh_token),
        expires_at=_refresh_expiry(),
    )

    return SessionTokens(
        access_token=create_access_token(user_id),
        refresh_token=refresh_token,
    )


async def refresh_session(
    db: AsyncSession,
    refresh_token: str | None,
) -> SessionTokens:
    """Exchange a refresh token for new tokens, or raise SessionError."""
    if not refresh_token:
        raise SessionError("session_invalid", "Not signed in.", True)

    stored = await get_refresh_token_by_hash(db, hash_token(refresh_token))

    if stored is None or stored.expires_at <= _now():
        raise SessionError("session_invalid", "Session expired.", True)

    if stored.revoked_at is not None:
        grace = timedelta(seconds=settings.refresh_reuse_grace_seconds)

        # Another tab rotated this token a moment ago. The browser already
        # holds the new cookies, so the front only has to retry.
        if stored.replaced_by_id and _now() - stored.revoked_at < grace:
            raise SessionError(
                "refresh_superseded",
                "Session was refreshed by another request.",
                False,
            )

        # An old token used again: it may have been stolen, so end every
        # session of this user.
        await revoke_all_user_tokens(db, stored.user_id)
        raise SessionError("refresh_reused", "Session expired.", True)

    user = await get_user_by_id(db, stored.user_id)

    if user is None or user.status != UserStatus.ACTIVE:
        await revoke_all_user_tokens(db, stored.user_id)
        raise SessionError("session_invalid", "Session expired.", True)

    new_refresh_token = secrets.token_urlsafe(32)

    rotated = await rotate_refresh_token(
        db,
        old_token_id=stored.refresh_token_id,
        user_id=user.user_id,
        new_token_hash=hash_token(new_refresh_token),
        expires_at=_refresh_expiry(),
    )

    # Lost a race with another request using the same token.
    if rotated is None:
        raise SessionError(
            "refresh_superseded",
            "Session was refreshed by another request.",
            False,
        )

    return SessionTokens(
        access_token=create_access_token(user.user_id),
        refresh_token=new_refresh_token,
    )


def set_session_cookies(response: Response, tokens: SessionTokens) -> None:
    cookies = {
        ACCESS_COOKIE: (
            tokens.access_token,
            settings.access_token_expire_minutes * 60,
        ),
        REFRESH_COOKIE: (
            tokens.refresh_token,
            settings.refresh_token_expire_days * 24 * 60 * 60,
        ),
    }

    for name, (value, max_age) in cookies.items():
        response.set_cookie(
            key=name,
            value=value,
            max_age=max_age,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
        )


def clear_session_cookies(response: Response) -> None:
    for name in (ACCESS_COOKIE, REFRESH_COOKIE):
        response.delete_cookie(
            key=name,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
        )
