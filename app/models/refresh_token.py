from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin


class RefreshTokenModel(CreatedAtMixin, Base):
    """
    One refresh token. Only its SHA-256 hash is stored.

    Each refresh revokes the used token and points `replaced_by_id` at the new
    one, so a revoked token that is used again can be recognised as reuse.
    """

    __tablename__ = "refresh_tokens"

    refresh_token_id: Mapped[UUID] = mapped_column(
        primary_key=True,
        default=uuid4,
        server_default=text("gen_random_uuid()"),
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.user_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    token_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    replaced_by_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "refresh_tokens.refresh_token_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
