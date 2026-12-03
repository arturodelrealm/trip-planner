from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from provider_mock.db import Base


class BookingRow(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        UniqueConstraint("caller", "idempotency_key"),
        UniqueConstraint("caller", "client_reference"),
    )

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    caller: Mapped[str] = mapped_column(String(256))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    client_reference: Mapped[str] = mapped_column(String(128))
    # Hash of the canonical request body; a replay with another body is a conflict.
    request_hash: Mapped[str] = mapped_column(String(64))
    # Immutable snapshot of the accepted offer, in contract shape.
    offer: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_message: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # A pending booking turns into `final_status` once the mock clock reaches `resolves_at`.
    resolves_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    final_status: Mapped[str | None] = mapped_column(String(16))
