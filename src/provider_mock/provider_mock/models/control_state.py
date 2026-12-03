from sqlalchemy import JSON, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from provider_mock.constants import FailureMode
from provider_mock.db import Base

CONTROL_STATE_ID = 1


class ControlState(Base):
    """Single row holding everything the control interface can change, persisted so a
    restart in the middle of a demo keeps the clock and armed scenarios."""

    __tablename__ = "control_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clock_offset_seconds: Mapped[float] = mapped_column(Float, default=0)
    failure_mode: Mapped[str] = mapped_column(String(32), default=FailureMode.NONE.value)
    supplier_overrides: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    next_booking_outcome: Mapped[str | None] = mapped_column(String(32), default=None)
    next_booking_lost_response: Mapped[bool] = mapped_column(default=False)
    next_booking_remaining: Mapped[int] = mapped_column(Integer, default=0)
