"""Document write use cases; each function owns its transaction."""

import hashlib
import uuid

import structlog
from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError, ErrorCode
from app.core.request_context import current_correlation_id
from app.documents.constants import DocumentFailure, DocumentStatus
from app.documents.models import Document
from app.documents.queries import (
    DocumentView,
    document_not_found,
    get_document,
    has_document_job,
    trip_state,
)
from app.documents.schemas import DocumentSnapshot, SnapshotTrip
from app.documents.storage import DocumentStorage, StoredFileMissing
from app.itinerary.queries import get_itinerary
from app.itinerary.schemas import ItineraryOut
from app.jobs.constants import JobKind, JobStatus
from app.jobs.service import enqueue_job
from app.trips import queries as trip_queries
from app.trips.dependencies import trip_not_found
from app.trips.models import Trip

logger = structlog.get_logger(__name__)


async def request_document(
    session: AsyncSession, *, trip_id: uuid.UUID, actor_id: uuid.UUID, clock: Clock
) -> tuple[DocumentView, bool]:
    """Snapshots the trip as it is now and queues the document's rendering, both in one
    transaction. Returns the document and whether this request created it: a document of the
    same trip state that has not failed is returned instead of a duplicate."""
    # Serializes requests for the trip, so two concurrent clicks create one document, and
    # keeps the trip from changing between the state check and the snapshot.
    await session.execute(select(Trip.id).where(Trip.id == trip_id).with_for_update())
    state = await trip_state(session, trip_id)
    existing = await session.scalar(
        select(Document.id)
        .where(
            Document.trip_id == trip_id,
            Document.trip_version == state.version,
            Document.last_event_id == state.last_event_id,
            Document.status != DocumentStatus.FAILED,
        )
        .order_by(Document.created_at.desc())
        .limit(1)
    )
    if existing is not None:
        await session.rollback()
        return await get_document(session, trip_id, existing), False

    now = clock.now()
    trip = await trip_queries.get_trip(session, trip_id, actor_id)
    if trip is None:
        raise trip_not_found()
    itinerary = await get_itinerary(session, trip_id, now)
    snapshot = DocumentSnapshot(
        trip=SnapshotTrip.model_validate(trip),
        trip_version=state.version,
        snapshot_at=now,
        itinerary=ItineraryOut.model_validate(itinerary),
    )
    document = Document(
        trip_id=trip_id,
        trip_version=state.version,
        last_event_id=state.last_event_id,
        snapshot=snapshot.model_dump(mode="json"),
        snapshot_at=now,
        status=DocumentStatus.QUEUED,
        actor_id=actor_id,
        correlation_id=current_correlation_id(),
        created_at=now,
        updated_at=now,
    )
    session.add(document)
    await session.flush()
    await _enqueue_generation(session, document, clock)
    await session.commit()
    return await get_document(session, trip_id, document.id), True


async def retry_document(
    session: AsyncSession, *, trip_id: uuid.UUID, document_id: uuid.UUID, clock: Clock
) -> DocumentView:
    """Queues the rendering again from the same snapshot, for a document that failed or whose
    job the queue gave up on. The content is identical to what the first run would have
    written."""
    document = await _locked_document(session, trip_id, document_id)
    live = await session.scalar(
        select(has_document_job(str(document.id), (JobStatus.QUEUED, JobStatus.RUNNING)))
    )
    if document.status == DocumentStatus.READY or live:
        raise AppError(
            ErrorCode.DOCUMENT_RETRY_NOT_ALLOWED,
            "This document is ready or is already being generated.",
            status.HTTP_409_CONFLICT,
        )
    document.status = DocumentStatus.QUEUED
    document.format = document.media_type = document.storage_key = document.sha256 = None
    document.size_bytes = None
    document.failure_code = document.failure_message = None
    document.updated_at = clock.now()
    await _enqueue_generation(session, document, clock)
    await session.commit()
    return await get_document(session, trip_id, document_id)


async def read_document_file(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    document_id: uuid.UUID,
    storage: DocumentStorage,
    clock: Clock,
) -> tuple[Document, bytes]:
    """The stored file of a ready document, verified against its recorded size and hash. A
    missing or altered file marks the document failed, so it is never served or listed as
    ready again until it is regenerated."""
    document = await session.scalar(
        select(Document)
        .where(Document.id == document_id, Document.trip_id == trip_id)
        .execution_options(populate_existing=True)
    )
    if document is None:
        raise document_not_found()
    if document.status != DocumentStatus.READY or document.storage_key is None:
        raise _not_ready("This document is not ready to download.")
    recorded_sha256 = document.sha256
    try:
        content = await storage.read(document.storage_key)
    except StoredFileMissing:
        failure = DocumentFailure.FILE_MISSING
    else:
        intact = (
            len(content) == document.size_bytes
            and hashlib.sha256(content).hexdigest() == recorded_sha256
        )
        if intact:
            return document, content
        failure = DocumentFailure.HASH_MISMATCH

    document = await _locked_document(session, trip_id, document_id)
    # A concurrent regeneration may have replaced the file and its record meanwhile.
    if document.status == DocumentStatus.READY and document.sha256 == recorded_sha256:
        document.status = DocumentStatus.FAILED
        document.failure_code = failure
        document.failure_message = "The stored file is missing or does not match its record."
        document.updated_at = clock.now()
        logger.warning("document_file_invalid", document_id=str(document_id), failure=failure)
    await session.commit()
    raise _not_ready(
        "The stored file is missing or does not match its record; generate it again."
    )


async def _locked_document(
    session: AsyncSession, trip_id: uuid.UUID, document_id: uuid.UUID
) -> Document:
    document = await session.scalar(
        select(Document)
        .where(Document.id == document_id, Document.trip_id == trip_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if document is None:
        raise document_not_found()
    return document


async def _enqueue_generation(session: AsyncSession, document: Document, clock: Clock) -> None:
    await enqueue_job(
        session,
        JobKind.GENERATE_DOCUMENT,
        {"document_id": str(document.id)},
        clock=clock,
        correlation_id=document.correlation_id,
    )


def _not_ready(message: str) -> AppError:
    return AppError(ErrorCode.DOCUMENT_NOT_READY, message, status.HTTP_409_CONFLICT)
