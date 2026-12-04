import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Enum, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.documents.constants import STORED_STATUSES, DocumentStatus


class Document(Base):
    """A trip document rendered from the snapshot stored with it. Rows are never deleted and
    the snapshot never changes after insert; the file fields are set once it is stored."""

    __tablename__ = "documents"
    __table_args__ = (Index("ix_documents_trip_id_created_at", "trip_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    trip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("trips.id"))
    trip_version: Mapped[int] = mapped_column(Integer)
    # Newest trip event at snapshot time: booking events do not bump the trip version.
    last_event_id: Mapped[int] = mapped_column(BigInteger)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    snapshot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(
            DocumentStatus,
            name="document_status",
            native_enum=False,
            create_constraint=True,
            length=16,
            values_callable=lambda statuses: [
                status.value for status in statuses if status in STORED_STATUSES
            ],
        )
    )
    # Stored per document, so changing the configured format never breaks older downloads.
    format: Mapped[str | None] = mapped_column(String(16))
    media_type: Mapped[str | None] = mapped_column(String(128))
    storage_key: Mapped[str | None] = mapped_column(String(255))
    sha256: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    failure_code: Mapped[str | None] = mapped_column(Text)
    failure_message: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    correlation_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
