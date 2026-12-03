from collections.abc import Mapping
from datetime import timedelta
from enum import StrEnum

import structlog
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.constants import JobStatus
from app.jobs.service import ClaimedJob, Registration
from app.jobs.worker import claim_next, run_claimed, run_once
from tests.conftest import (
    FrozenClock,
    enqueue_one,
    marker_count,
    marker_id,
    stored_job,
    worker_options,
    write_marker,
)

LEASE = timedelta(seconds=300)


class TestJobKind(StrEnum):
    __test__ = False

    MARK = "test_mark"
    MARK_PER_ATTEMPT = "test_mark_per_attempt"
    EXPLODE = "test_explode"


async def mark(session: AsyncSession, job: ClaimedJob) -> None:
    await write_marker(session, marker_id(job.id))


async def mark_per_attempt(session: AsyncSession, job: ClaimedJob) -> None:
    await write_marker(session, marker_id(job.id, str(job.attempt)))


async def explode(session: AsyncSession, job: ClaimedJob) -> None:
    await write_marker(session, marker_id(job.id))
    raise RuntimeError("handler failed after writing")


REGISTRY: Mapping[str, Registration] = {
    TestJobKind.MARK: Registration(handler=mark, max_attempts=5),
    TestJobKind.MARK_PER_ATTEMPT: Registration(handler=mark_per_attempt, max_attempts=5),
    TestJobKind.EXPLODE: Registration(handler=explode, max_attempts=5),
}


async def test_expired_lease_is_reclaimed_and_completes_once(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    job_id = await enqueue_one(db_session, clock, TestJobKind.MARK)
    sessionmaker = app.state.sessionmaker

    crashed = await claim_next(sessionmaker, clock, LEASE)
    assert crashed is not None
    assert crashed.attempt == 1
    # The crashed run's side effect already landed, as an external effect would have.
    async with sessionmaker() as session:
        await mark(session, crashed)
        await session.commit()

    clock.advance(LEASE)
    assert await claim_next(sessionmaker, clock, LEASE) is None
    assert await run_once(sessionmaker, REGISTRY, clock, worker_options()) is False

    clock.advance(timedelta(seconds=1))
    assert await run_once(sessionmaker, REGISTRY, clock, worker_options()) is True

    job = await stored_job(app, job_id)
    assert job.status == JobStatus.SUCCEEDED
    assert job.attempts == 2
    assert job.finished_at == clock.now()
    assert job.locked_until is None
    assert await marker_count(app, marker_id(job_id)) == 1
    assert await run_once(sessionmaker, REGISTRY, clock, worker_options()) is False


async def test_stale_completion_is_rejected_by_fence(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    job_id = await enqueue_one(db_session, clock, TestJobKind.MARK_PER_ATTEMPT)
    sessionmaker = app.state.sessionmaker

    stale = await claim_next(sessionmaker, clock, LEASE)
    assert stale is not None
    clock.advance(LEASE + timedelta(seconds=1))
    current = await claim_next(sessionmaker, clock, LEASE)
    assert current is not None
    assert (stale.attempt, current.attempt) == (1, 2)

    with structlog.testing.capture_logs() as logs:
        await run_claimed(sessionmaker, stale, REGISTRY, clock, worker_options())

    assert await marker_count(app, marker_id(job_id, "1")) == 0
    job = await stored_job(app, job_id)
    assert job.status == JobStatus.RUNNING
    assert job.attempts == 2
    assert job.locked_until == clock.now() + LEASE
    assert job.finished_at is None
    lost = [entry for entry in logs if entry["event"] == "job_lease_lost"]
    assert len(lost) == 1
    assert lost[0]["job_id"] == str(job_id)

    await run_claimed(sessionmaker, current, REGISTRY, clock, worker_options())

    assert await marker_count(app, marker_id(job_id, "2")) == 1
    job = await stored_job(app, job_id)
    assert job.status == JobStatus.SUCCEEDED
    assert job.attempts == 2


async def test_handler_writes_commit_atomically_with_completion(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    succeeding = await enqueue_one(db_session, clock, TestJobKind.MARK)
    sessionmaker = app.state.sessionmaker

    assert await run_once(sessionmaker, REGISTRY, clock, worker_options()) is True
    assert await marker_count(app, marker_id(succeeding)) == 1
    assert (await stored_job(app, succeeding)).status == JobStatus.SUCCEEDED

    failing = await enqueue_one(db_session, clock, TestJobKind.EXPLODE)
    assert await run_once(sessionmaker, REGISTRY, clock, worker_options()) is True

    assert await marker_count(app, marker_id(failing)) == 0
    job = await stored_job(app, failing)
    assert job.status == JobStatus.QUEUED
    assert job.last_error == "RuntimeError: handler failed after writing"
    assert job.finished_at is None
