import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.money import MoneyNumeric
from app.provider.interface import Category


class ItineraryItem(Base):
    """An option selected for the trip, with the last quote the group saw. The quote is an
    estimate, never a booking. `quote_snapshot` keeps the provider's terms as received,
    including the local offsets of the schedule that the timestamp columns drop."""

    __tablename__ = "itinerary_items"
    __table_args__ = (
        UniqueConstraint("trip_id", "offer_id"),
        # Items are listed in schedule order.
        Index("ix_itinerary_items_trip_id_starts_at", "trip_id", "starts_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    trip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("trips.id"))
    # The contract bounds offer ids to 128 characters; revisions are unbounded.
    offer_id: Mapped[str] = mapped_column(String(128))
    category: Mapped[Category] = mapped_column(
        Enum(
            Category,
            name="item_category",
            native_enum=False,
            create_constraint=True,
            length=16,
            values_callable=lambda categories: [category.value for category in categories],
        )
    )
    quote_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    quoted_price: Mapped[Decimal] = mapped_column(MoneyNumeric)
    quote_revision: Mapped[str] = mapped_column(Text)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    quoted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
