import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.core.money import Currency, MoneyAmount
from app.documents.constants import DocumentStatus
from app.itinerary.schemas import ItineraryOut


class SnapshotTrip(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    destinations: list[str]
    starts_on: date
    ends_on: date
    travelers: int
    budget_amount: MoneyAmount
    currency: Currency = Currency.USD


class DocumentSnapshot(BaseModel):
    """Everything a document shows, frozen when it was requested. Renderers read only this,
    so a document never reflects later edits and regenerating it gives the same content."""

    trip: SnapshotTrip
    trip_version: int
    snapshot_at: datetime
    itinerary: ItineraryOut


class DocumentOut(BaseModel):
    """`generating` means a worker is rendering it now. `outdated` means the trip changed
    after the snapshot; the document still shows the trip as it was at `snapshot_at`. The
    file fields are set once the document is `ready`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trip_id: uuid.UUID
    trip_version: int
    snapshot_at: datetime
    status: DocumentStatus
    outdated: bool
    format: str | None
    media_type: str | None
    size_bytes: int | None
    sha256: str | None
    failure_code: str | None
    failure_message: str | None
    created_at: datetime
    updated_at: datetime


def load_snapshot(data: dict[str, Any]) -> DocumentSnapshot:
    """Reads a stored snapshot. It was dumped by field name, while some nested response models
    validate from ORM attribute names, so validation must accept field names."""
    return DocumentSnapshot.model_validate(data, by_name=True)
