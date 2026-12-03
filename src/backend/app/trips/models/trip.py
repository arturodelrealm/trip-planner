import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.money import MoneyNumeric
from app.trips.constants import MAX_TRAVELERS, MIN_TRAVELERS


class Trip(Base):
    """Aggregate root. `version` guards every trip and itinerary write."""

    __tablename__ = "trips"
    __table_args__ = (
        CheckConstraint("ends_on >= starts_on", name="dates_ordered"),
        CheckConstraint(
            f"travelers BETWEEN {MIN_TRAVELERS} AND {MAX_TRAVELERS}", name="travelers_range"
        ),
        CheckConstraint("budget_amount >= 0", name="budget_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    travelers: Mapped[int] = mapped_column(Integer)
    budget_amount: Mapped[Decimal] = mapped_column(MoneyNumeric)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
