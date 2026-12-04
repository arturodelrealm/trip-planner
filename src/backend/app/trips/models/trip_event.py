import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Enum, ForeignKey, Identity, Index, Integer
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.trips.constants import TripEventKind


class TripEvent(Base):
    """Append-only log of trip changes; never updated or deleted."""

    __tablename__ = "trip_events"
    __table_args__ = (Index("ix_trip_events_trip_id_id", "trip_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    trip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("trips.id"))
    trip_version: Mapped[int] = mapped_column(Integer)
    kind: Mapped[TripEventKind] = mapped_column(
        Enum(
            TripEventKind,
            name="trip_event_kind",
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda kinds: [kind.value for kind in kinds],
        )
    )
    # Null for events the worker writes on no user's behalf.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
