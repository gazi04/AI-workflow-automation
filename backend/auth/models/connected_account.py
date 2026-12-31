from core.database import Base
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    String,
    DateTime,
    ForeignKey,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from user.models.user import User

import uuid


class ConnectedAccount(Base):
    __tablename__ = "connected_accounts"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "provider", name="uq_connected_accounts_user_provider"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_account_id: Mapped[str] = mapped_column(String(255), nullable=False)

    is_connected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    last_synced_history_id: Mapped[Optional[str]] = mapped_column(Text)
    last_synced_started_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Set when a Pub/Sub notification arrives while a sync is in progress, so the
    # owning sync re-runs one more fetch after finishing instead of dropping it.
    sync_pending: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # High-water mark of the newest historyId observed across notifications. The
    # baseline is advanced to this after a successful drain, not to any single
    # notification's id.
    latest_observed_history_id: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True
    )

    # When messages first started failing to sync. Set while the baseline is held
    # back for them, cleared by the next complete sync.
    sync_failing_since: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    access_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    refresh_token: Mapped[Optional[str]] = mapped_column(Text)

    token_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )

    # Space-delimited, matching OAuth's own scope parameter convention.
    scope: Mapped[Optional[str]] = mapped_column(Text)
    metadata_account: Mapped[dict] = mapped_column(JSONB, default=dict)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    user: Mapped["User"] = relationship(
        "user.models.user.User", back_populates="connected_accounts"
    )
