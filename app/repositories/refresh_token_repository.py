from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.refresh_token import RefreshTokenModel


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def create_refresh_token(
    db: AsyncSession,
    user_id: UUID,
    token_hash: str,
    expires_at: datetime,
) -> RefreshTokenModel:
    token = RefreshTokenModel(
        user_id=user_id,
        token_hash=token_hash,
        expires_at=expires_at,
    )

    db.add(token)
    await db.commit()
    await db.refresh(token)

    return token


async def get_refresh_token_by_hash(
    db: AsyncSession,
    token_hash: str,
) -> RefreshTokenModel | None:
    result = await db.execute(
        select(RefreshTokenModel).where(
            RefreshTokenModel.token_hash == token_hash
        )
    )

    return result.scalar_one_or_none()


async def rotate_refresh_token(
    db: AsyncSession,
    old_token_id: UUID,
    user_id: UUID,
    new_token_hash: str,
    expires_at: datetime,
) -> RefreshTokenModel | None:
    """
    Revoke the old token and create its replacement in one transaction.

    Returns None if the old token was already revoked, e.g. because another
    request rotated it a moment earlier.
    """
    new_token = RefreshTokenModel(
        user_id=user_id,
        token_hash=new_token_hash,
        expires_at=expires_at,
    )
    db.add(new_token)
    await db.flush()

    # The "revoked_at IS NULL" condition makes this safe when two requests
    # use the same token at once: only one of them updates the row.
    result = await db.execute(
        update(RefreshTokenModel)
        .where(
            RefreshTokenModel.refresh_token_id == old_token_id,
            RefreshTokenModel.revoked_at.is_(None),
        )
        .values(
            revoked_at=_now(),
            replaced_by_id=new_token.refresh_token_id,
        )
    )

    if result.rowcount == 0:
        await db.rollback()
        return None

    await db.commit()
    await db.refresh(new_token)

    return new_token


async def revoke_refresh_token(
    db: AsyncSession,
    token_hash: str,
) -> None:
    await db.execute(
        update(RefreshTokenModel)
        .where(
            RefreshTokenModel.token_hash == token_hash,
            RefreshTokenModel.revoked_at.is_(None),
        )
        .values(revoked_at=_now())
    )
    await db.commit()


async def revoke_all_user_tokens(
    db: AsyncSession,
    user_id: UUID,
) -> None:
    await db.execute(
        update(RefreshTokenModel)
        .where(
            RefreshTokenModel.user_id == user_id,
            RefreshTokenModel.revoked_at.is_(None),
        )
        .values(revoked_at=_now())
    )
    await db.commit()
