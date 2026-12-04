from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from jose import JWTError, jwt

from app.config import settings
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import UserModel, UserStatus
from app.repositories.user_repository import get_user_by_id
from app.services.session import ACCESS_COOKIE

async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> UserModel:

    # The access token only ever travels in the httpOnly session cookie.
    token = request.cookies.get(ACCESS_COOKIE)

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated.",
        )

    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )

        user_id = payload.get("sub")

        if not user_id or payload.get("type") != "access":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token.",
            )

        user_uuid = UUID(user_id)

    except (JWTError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        )

    user = await get_user_by_id(
        db=db,
        user_id=user_uuid,
    )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found.",
        )

    if user.status != UserStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled.",
        )

    return user