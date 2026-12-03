from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, DateTime, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from provider_mock.db import Base


class OfferRow(Base):
    """Current quote terms. The id is derived from the template and the search, so a
    repeated search finds the same row; later changes (expiry, price, availability) are
    applied here and change the revision."""

    __tablename__ = "offers"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    template_id: Mapped[str] = mapped_column(String(128))
    provider_id: Mapped[str] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(String(2000))
    destination: Mapped[str] = mapped_column(String(200))
    origin: Mapped[str | None] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    starts_zone: Mapped[str] = mapped_column(String(64))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_zone: Mapped[str] = mapped_column(String(64))
    travelers: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True))
    available: Mapped[bool]
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revision: Mapped[str] = mapped_column(String(64))
    restrictions: Mapped[list[str]] = mapped_column(JSON)
    scenario: Mapped[str] = mapped_column(String(32))
    sells_out_after: Mapped[int] = mapped_column(Integer)
    quote_fetches: Mapped[int] = mapped_column(Integer, default=0)
