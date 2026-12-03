import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.request_context import current_correlation_id
from app.jobs.constants import JobStatus
from app.jobs.models import Job


@dataclass(frozen=True)
class ClaimedJob:
    """What a handler sees of a claimed job. `attempt` is the claim's fencing token."""

    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    attempt: int
    correlation_id: str | None


# A handler writes through the given session and never commits; the worker commits its writes
# together with the job's completion.
Handler = Callable[[AsyncSession, ClaimedJob], Awaitable[None]]


@dataclass(frozen=True)
class Registration:
    handler: Handler
    # None uses the worker's default.
    max_attempts: int | None = None


async def enqueue_job(
    session: AsyncSession,
    kind: StrEnum,
    payload: Mapping[str, Any],
    *,
    clock: Clock,
    run_at: datetime | None = None,
    correlation_id: str | None = None,
) -> Job:
    """Adds a job to the caller's transaction so it commits or rolls back together with the
    state change that needs it; the caller commits. Payloads carry ids only, never entities.
    """
    now = clock.now()
    job = Job(
        kind=str(kind),
        payload=dict(payload),
        status=JobStatus.QUEUED,
        attempts=0,
        run_at=run_at or now,
        correlation_id=correlation_id or current_correlation_id(),
        created_at=now,
        updated_at=now,
    )
    session.add(job)
    await session.flush()
    return job
