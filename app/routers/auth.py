from fastapi import APIRouter, HTTPException, status, Depends

from app.dependencies import get_current_user
from app.models.user import UserModel, UserStatus
from app.schemas.auth import (
    TokenResponse,
    UserCreate,
    UserLogin,
    UserResponse,
)
from app.services.password import (
    hash_password,
    verify_password,
)
from app.services.session import (
    REFRESH_COOKIE,
    SessionError,
    clear_session_cookies,
    hash_token,
    refresh_session,
    set_session_cookies,
    start_session,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.repositories.refresh_token_repository import revoke_refresh_token
from app.repositories.user_repository import (
    create_user,
    get_user_by_email,
    get_user_by_id,
)
import secrets
from uuid import UUID

from authlib.integrations.starlette_client import OAuthError
from fastapi import Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from app.services.google_oauth import oauth
from app.services.redis_client import redis_client
from app.config import settings
from sqlalchemy import select
from pydantic import BaseModel, Field

class GoogleCodeExchange(BaseModel):
    code: str = Field(min_length=20, max_length=200)


router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)

@router.get(
    "/me",
    response_model=UserResponse,
)
async def get_me(
    current_user: UserModel = Depends(
        get_current_user
    ),
):
    return UserResponse(
        id=current_user.user_id,
        email=current_user.email,
    )

@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED
)
async def register(
    request: UserCreate,
    db: AsyncSession = Depends(get_db),
):

    email = str(request.email).strip().lower()
    existing_user = await get_user_by_email(
        db,
        email,
    )

    if existing_user is not None:
        raise HTTPException(
            status_code=409,
            detail="Email is already registered.",
        )

    password_hash = hash_password(
        request.password
    )

    try:
        user = await create_user(
            db=db,
            email=email,
            password_hash=password_hash,
        )
    except IntegrityError:
        # A concurrent registration may have inserted
        # this email after our initial lookup.
        await db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered.",
        )

    return UserResponse(
        id=user.user_id,
        email=user.email,
    )

@router.post(
    "/login",
    response_model=TokenResponse,
)
async def login(
    request: UserLogin,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    email = str(request.email).strip().lower()
    user = await get_user_by_email(db, email)

    if user is None or user.password_hash is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    password_valid = verify_password(
        request.password,
        user.password_hash,
    )

    if not password_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    if user.status != UserStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled.",
        )

    tokens = await start_session(db, user.user_id)
    set_session_cookies(response, tokens)

    # The token is also returned in the body for API clients and for the
    # front until it switches to cookies.
    return TokenResponse(
        access_token=tokens.access_token,
    )

@router.get("/google/login")
async def google_login(request: Request):
    client = oauth.create_client("google")
    return await client.authorize_redirect(
        request,
        settings.google_redirect_uri,
    )

@router.get("/google/callback")
async def google_callback(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    client = oauth.create_client("google")

    try:
        token = await client.authorize_access_token(request)
        user_info = token.get("userinfo")

        if not user_info:
            return RedirectResponse(
                f"{settings.frontend_url}/login?error=google_login_failed"
            )

        google_sub = user_info.get("sub")
        email = user_info.get("email")

        if (
            not google_sub
            or not email
            or user_info.get("email_verified") is not True
        ):
            return RedirectResponse(
                f"{settings.frontend_url}/login?error=google_email_unverified"
            )

        email = email.strip().lower()

        result = await db.execute(
            select(UserModel).where(
                UserModel.google_sub == google_sub
            )
        )
        user = result.scalar_one_or_none()

        if user is None:
            existing = await get_user_by_email(db, email)

            # Never silently link an existing account by email alone.
            if existing is not None:
                return RedirectResponse(
                    f"{settings.frontend_url}/login?error=account_exists"
                )

            user = await create_user(
                db=db,
                email=email,
                password_hash=None,
                google_sub=google_sub,
            )

        if user.status != UserStatus.ACTIVE:
            return RedirectResponse(
                f"{settings.frontend_url}/login?error=account_disabled"
            )

        code = secrets.token_urlsafe(32)
        code_hash = hash_token(code)

        await redis_client.set(
            f"google-login:{code_hash}",
            str(user.user_id),
            ex=60,
            nx=True,
        )

        return RedirectResponse(
            f"{settings.frontend_url}/auth/google/callback?code={code}",
            status_code=302,
        )

    except OAuthError:
        return RedirectResponse(
            f"{settings.frontend_url}/login?error=google_login_failed"
        )

@router.post("/google/exchange", response_model=TokenResponse)
async def google_exchange(
    request: GoogleCodeExchange,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    code_hash = hash_token(request.code)

    user_id = await redis_client.getdel(
        f"google-login:{code_hash}"
    )

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Login code is invalid or expired.",
        )

    try:
        user_uuid = UUID(user_id)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid login code.",
        )

    # The account may have been disabled since the code was issued.
    user = await get_user_by_id(db, user_uuid)

    if user is None or user.status != UserStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled.",
        )

    tokens = await start_session(db, user.user_id)
    set_session_cookies(response, tokens)

    return TokenResponse(access_token=tokens.access_token)


@router.post(
    "/refresh",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={401: {"description": "Session expired or refresh token reused"}},
)
async def refresh(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Swap the `refresh_token` cookie for new session cookies.

    On failure the body is `{"detail": ..., "code": ...}` where `code` is
    `session_invalid`, `refresh_reused` or `refresh_superseded`. For
    `refresh_superseded` the cookies are kept: another request already
    refreshed the session, so the caller should simply retry.
    """
    try:
        tokens = await refresh_session(
            db,
            request.cookies.get(REFRESH_COOKIE),
        )
    except SessionError as error:
        failure = JSONResponse(
            {"detail": error.detail, "code": error.code},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

        if error.clear_cookies:
            clear_session_cookies(failure)

        return failure

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    set_session_cookies(response, tokens)

    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    refresh_token = request.cookies.get(REFRESH_COOKIE)

    if refresh_token:
        await revoke_refresh_token(db, hash_token(refresh_token))

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response)

    return response