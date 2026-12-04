import uuid
from dataclasses import dataclass
from datetime import datetime

from fastapi import status
from sqlalchemy import ColumnElement, String, cast, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.documents.constants import DocumentStatus
from app.documents.models import Document
from app.jobs.constants import JobKind, JobStatus
from app.jobs.models import Job
from app.trips.models import Trip, TripEvent


@dataclass(frozen=True)
class DocumentView:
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


@dataclass(frozen=True)
class TripState:
    version: int
    # Newest trip event; booking events change it without bumping the version.
    last_event_id: int


def document_not_found() -> AppError:
    return AppError(ErrorCode.DOCUMENT_NOT_FOUND, "Document not found.", status.HTTP_404_NOT_FOUND)


def has_document_job(
    document_id: ColumnElement[str] | str, statuses: tuple[JobStatus, ...]
) -> ColumnElement[bool]:
    """Whether a generation job of the document is in one of `statuses`."""
    return exists().where(
        Job.kind == JobKind.GENERATE_DOCUMENT,
        Job.status.in_(statuses),
        Job.payload["document_id"].astext == document_id,
    )


async def trip_state(session: AsyncSession, trip_id: uuid.UUID) -> TripState:
    version = (await session.execute(select(Trip.version).where(Trip.id == trip_id))).scalar_one()
    last_event_id = await session.scalar(
        select(func.coalesce(func.max(TripEvent.id), 0)).where(TripEvent.trip_id == trip_id)
    )
    return TripState(version=version, last_event_id=last_event_id or 0)


async def list_documents(session: AsyncSession, trip_id: uuid.UUID) -> list[DocumentView]:
    """The trip's documents, newest first. Callers authorize first."""
    return await _views(session, trip_id)


async def get_document(
    session: AsyncSession, trip_id: uuid.UUID, document_id: uuid.UUID
) -> DocumentView:
    """Scoped to the trip, so a document id never reveals another trip's document."""
    views = await _views(session, trip_id, document_id)
    if not views:
        raise document_not_found()
    return views[0]


async def _views(
    session: AsyncSession, trip_id: uuid.UUID, document_id: uuid.UUID | None = None
) -> list[DocumentView]:
    generating = has_document_job(cast(Document.id, String), (JobStatus.RUNNING,))
    query = (
        select(Document, generating.label("generating"))
        .where(Document.trip_id == trip_id)
        .order_by(Document.created_at.desc(), Document.id)
        .execution_options(populate_existing=True)
    )
    if document_id is not None:
        query = query.where(Document.id == document_id)
    rows = (await session.execute(query)).all()
    if not rows:
        return []
    state = await trip_state(session, trip_id)
    return [_view(document, running, state) for document, running in rows]


def _view(document: Document, running: bool, state: TripState) -> DocumentView:
    shown = (
        DocumentStatus.GENERATING
        if document.status == DocumentStatus.QUEUED and running
        else document.status
    )
    return DocumentView(
        id=document.id,
        trip_id=document.trip_id,
        trip_version=document.trip_version,
        snapshot_at=document.snapshot_at,
        status=shown,
        outdated=(
            document.trip_version < state.version or document.last_event_id < state.last_event_id
        ),
        format=document.format,
        media_type=document.media_type,
        size_bytes=document.size_bytes,
        sha256=document.sha256,
        failure_code=document.failure_code,
        failure_message=document.failure_message,
        created_at=document.created_at,
        updated_at=document.updated_at,
    )
