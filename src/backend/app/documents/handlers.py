"""Document job handler: render the stored snapshot, store the file atomically, then record
it as ready. The row turns `ready` only in the transaction that completes the job, after the
file is in place and hashed, so a crash at any point leaves the document queued and the job
reruns, writing the same bytes again."""

import hashlib
import uuid

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.documents.constants import DOCUMENT_MAX_ATTEMPTS, DocumentFailure, DocumentStatus
from app.documents.models import Document
from app.documents.rendering import DocumentRenderer
from app.documents.schemas import DocumentSnapshot
from app.documents.storage import DocumentStorage
from app.jobs.service import ClaimedJob

logger = structlog.get_logger(__name__)

MAX_FAILURE_MESSAGE = 500


async def generate_document(
    session: AsyncSession,
    job: ClaimedJob,
    *,
    renderer: DocumentRenderer,
    storage: DocumentStorage,
    clock: Clock,
) -> None:
    document_id = uuid.UUID(job.payload["document_id"])
    document = await session.get(Document, document_id, populate_existing=True)
    # A duplicate or stale run finds the document already settled and writes nothing.
    if document is None or document.status != DocumentStatus.QUEUED:
        logger.info("document_job_skipped", document_id=str(document_id))
        return
    snapshot = DocumentSnapshot.model_validate(document.snapshot)
    key = f"{document_id}.{renderer.extension}"
    # Nothing is written to the database before the file is stored; release the connection.
    await session.rollback()
    try:
        content = renderer.render(snapshot)
        await storage.write(key, content)
    except Exception as exc:
        # Earlier attempts raise so the queue retries them with backoff.
        if job.attempt < DOCUMENT_MAX_ATTEMPTS:
            raise
        logger.warning("document_generation_failed", document_id=str(document_id))
        document = await _locked_queued(session, document_id)
        if document is not None:
            document.status = DocumentStatus.FAILED
            document.failure_code = DocumentFailure.RENDER_FAILED
            document.failure_message = f"{type(exc).__name__}: {exc}"[:MAX_FAILURE_MESSAGE]
            document.updated_at = clock.now()
        return

    document = await _locked_queued(session, document_id)
    if document is None:
        return
    document.status = DocumentStatus.READY
    document.format = renderer.format
    document.media_type = renderer.media_type
    document.storage_key = key
    document.sha256 = hashlib.sha256(content).hexdigest()
    document.size_bytes = len(content)
    document.updated_at = clock.now()
    logger.info("document_ready", document_id=str(document_id), size_bytes=len(content))


async def _locked_queued(session: AsyncSession, document_id: uuid.UUID) -> Document | None:
    return await session.scalar(
        select(Document)
        .where(Document.id == document_id, Document.status == DocumentStatus.QUEUED)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
