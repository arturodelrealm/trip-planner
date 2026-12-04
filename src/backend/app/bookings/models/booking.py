import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.bookings.constants import ACTIVE_STATUSES, BookingStatus
from app.core.db import Base
from app.core.money import MoneyNumeric

_ACTIVE_SQL = ", ".join(f"'{status}'" for status in BookingStatus if status in ACTIVE_STATUSES)


class Booking(Base):
    """One booking attempt of an itinerary item, written before the provider is called.
    Rows are never deleted, and the accepted offer and price never change after insert."""

    __tablename__ = "bookings"
    __table_args__ = (
        # A retried request with the same intent finds the existing booking.
        UniqueConstraint("trip_id", "intent_id"),
        # At most one booking per item that may exist, or exists, at the provider.
        Index(
            "uq_bookings_itinerary_item_id_active",
            "itinerary_item_id",
            unique=True,
            postgresql_where=text(f"status IN ({_ACTIVE_SQL})"),
        ),
        Index("ix_bookings_trip_id_created_at", "trip_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    trip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("trips.id"))
    # Kept when the item is removed later, so the booking history survives.
    itinerary_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("itinerary_items.id", ondelete="SET NULL")
    )
    intent_id: Mapped[uuid.UUID]
    offer_id: Mapped[str] = mapped_column(String(128))
    client_reference: Mapped[str] = mapped_column(String(128), unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(255), unique=True)
    accepted_offer: Mapped[dict[str, Any]] = mapped_column(JSONB)
    accepted_price: Mapped[Decimal] = mapped_column(MoneyNumeric)
    accepted_revision: Mapped[str] = mapped_column(Text)
    status: Mapped[BookingStatus] = mapped_column(
        Enum(
            BookingStatus,
            name="booking_status",
            native_enum=False,
            create_constraint=True,
            length=16,
            values_callable=lambda statuses: [status.value for status in statuses],
        )
    )
    provider_booking_id: Mapped[str | None] = mapped_column(String(128))
    failure_code: Mapped[str | None] = mapped_column(Text)
    failure_message: Mapped[str | None] = mapped_column(Text)
    last_provider_request_id: Mapped[str | None] = mapped_column(Text)
    correlation_id: Mapped[str | None] = mapped_column(Text)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
