import asyncio
import random
from collections.abc import Mapping
from datetime import timedelta
from enum import StrEnum

import pytest
import structlog
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.jobs.constants import JobStatus
from app.jobs.service import ClaimedJob, Registration
from app.jobs.worker import (
    MAX_ERROR_LENGTH,
    backoff_delay,
    claim_next,
    complete_job,
    fail_job,
    run_claimed,
    run_once,
)
from tests.conftest import (
    JITTER_SEED,
    FrozenClock,
    enqueue_one,
    marker_count,
    marker_id,
    stored_job,
    worker_options,
    write_marker,
)

LEASE = timedelta(seconds=300)
BASE = 2.0
CAP = 300.0


class TestJobKind(StrEnum):
    __test__ = False

    BOOM = "test_boom"
    HANG = "test_hang"
    TRACK = "test_track"
    UNREGISTERED = "test_unregistered"


async def boom(session: AsyncSession, job: ClaimedJob) -> None:
    await write_marker(session, marker_id(job.id, str(job.attempt)))
    raise RuntimeError(f"boom {job.attempt}")


def test_backoff_delay_bounds() -> None:
    rand = random.Random(JITTER_SEED)  # noqa: S311 - test jitter, not security-sensitive
    delays = [backoff_delay(attempt, base=BASE, cap=CAP, rand=rand) for attempt in range(1, 13)]

    for attempt, delay in enumerate(delays, start=1):
        ceiling = min(CAP, BASE * 2 ** (attempt - 1))
        assert timedelta(seconds=0.5 * ceiling) <= delay <= timedelta(seconds=ceiling)
        assert delay <= timedelta(seconds=CAP)

    replay = random.Random(JITTER_SEED)  # noqa: S311 - test jitter, not security-sensitive
    assert delays == [
        backoff_delay(attempt, base=BASE, cap=CAP, rand=replay) for attempt in range(1, 13)
    ]


async def test_failing_handler_retries_with_backoff_then_fails(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    registry: Mapping[str, Registration] = {
        TestJobKind.BOOM: Registration(handler=boom, max_attempts=3)
    }
    options = worker_options(backoff_base=BASE, backoff_cap=CAP)
    expected_jitter = random.Random(JITTER_SEED)  # noqa: S311 - test jitter, not security-sensitive
    job_id = await enqueue_one(db_session, clock, TestJobKind.BOOM)
    sessionmaker = app.state.sessionmaker

    for attempt in (1, 2):
        with structlog.testing.capture_logs() as logs:
            assert await run_once(sessionmaker, registry, clock, options) is True
        assert [entry["event"] for entry in logs if entry["event"].startswith("job_")] == [
            "job_started",
            "job_retry_scheduled",
        ]

        job = await stored_job(app, job_id)
        delay = backoff_delay(attempt, base=BASE, cap=CAP, rand=expected_jitter)
        ceiling = timedelta(seconds=min(CAP, BASE * 2 ** (attempt - 1)))
        assert job.status == JobStatus.QUEUED
        assert job.attempts == attempt
        assert job.locked_until is None
        assert job.finished_at is None
        assert job.run_at == clock.now() + delay
        assert clock.now() + ceiling / 2 <= job.run_at <= clock.now() + ceiling
        assert job.last_error == f"RuntimeError: boom {attempt}"
        assert await marker_count(app, marker_id(job_id, str(attempt))) == 0

        clock.advance(delay - timedelta(microseconds=1))
        assert await run_once(sessionmaker, registry, clock, options) is False
        clock.advance(timedelta(microseconds=1))

    with structlog.testing.capture_logs() as logs:
        assert await run_once(sessionmaker, registry, clock, options) is True
    assert [entry["event"] for entry in logs if entry["event"].startswith("job_")] == [
        "job_started",
        "job_failed",
    ]

    job = await stored_job(app, job_id)
    assert job.status == JobStatus.FAILED
    assert job.attempts == 3
    assert job.finished_at == clock.now()
    assert job.locked_until is None
    assert job.last_error == "RuntimeError: boom 3"
    clock.advance(timedelta(days=30))
    assert await run_once(sessionmaker, registry, clock, options) is False
    assert (await stored_job(app, job_id)).status == JobStatus.FAILED


async def test_unknown_kind_fails_immediately(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    registry: Mapping[str, Registration] = {TestJobKind.BOOM: Registration(handler=boom)}
    job_id = await enqueue_one(db_session, clock, TestJobKind.UNREGISTERED)
    sessionmaker = app.state.sessionmaker

    assert await run_once(sessionmaker, registry, clock, worker_options()) is True

    job = await stored_job(app, job_id)
    assert job.status == JobStatus.FAILED
    assert job.attempts == 1
    assert job.finished_at == clock.now()
    assert job.locked_until is None
    assert job.last_error == "unknown job kind: test_unregistered"
    clock.advance(LEASE + timedelta(days=1))
    assert await run_once(sessionmaker, registry, clock, worker_options()) is False


@pytest.mark.parametrize(
    ("max_attempts", "expected_status"),
    [(1, JobStatus.FAILED), (3, JobStatus.QUEUED)],
)
async def test_handler_timeout_counts_as_failed_attempt(
    app: FastAPI,
    db_session: AsyncSession,
    clock: FrozenClock,
    max_attempts: int,
    expected_status: JobStatus,
) -> None:
    never = asyncio.Event()
    reached = asyncio.Event()

    async def hang(session: AsyncSession, job: ClaimedJob) -> None:
        await write_marker(session, marker_id(job.id))
        reached.set()
        await never.wait()

    registry: Mapping[str, Registration] = {
        TestJobKind.HANG: Registration(handler=hang, max_attempts=max_attempts)
    }
    options = worker_options(handler_timeout=timedelta(seconds=0.05))
    job_id = await enqueue_one(db_session, clock, TestJobKind.HANG)

    assert await run_once(app.state.sessionmaker, registry, clock, options) is True

    # The marker was written before the timeout, so its absence proves the rollback.
    assert reached.is_set()
    job = await stored_job(app, job_id)
    assert job.status == expected_status
    assert job.attempts == 1
    assert job.locked_until is None
    assert job.last_error is not None
    assert job.last_error.startswith("TimeoutError")
    if expected_status == JobStatus.QUEUED:
        assert job.run_at > clock.now()
        assert job.finished_at is None
    else:
        assert job.finished_at == clock.now()
    assert await marker_count(app, marker_id(job_id)) == 0


async def test_exhausted_attempts_at_claim_marks_failed_without_running(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    calls: list[int] = []

    async def track(session: AsyncSession, job: ClaimedJob) -> None:
        calls.append(job.attempt)

    # No per-kind limit, so the worker's default applies.
    registry: Mapping[str, Registration] = {TestJobKind.TRACK: Registration(handler=track)}
    options = worker_options(default_max_attempts=2)
    job_id = await enqueue_one(db_session, clock, TestJobKind.TRACK)
    sessionmaker = app.state.sessionmaker

    for attempt in (1, 2):
        crashed = await claim_next(sessionmaker, clock, LEASE)
        assert crashed is not None
        assert crashed.attempt == attempt
        clock.advance(LEASE + timedelta(seconds=1))

    assert await run_once(sessionmaker, registry, clock, options) is True

    assert calls == []
    job = await stored_job(app, job_id)
    assert job.status == JobStatus.FAILED
    assert job.attempts == 3
    assert job.finished_at == clock.now()
    assert job.locked_until is None
    assert job.last_error is not None
    assert job.last_error.startswith("attempts exhausted")
    assert await run_once(sessionmaker, registry, clock, options) is False


async def test_stale_failure_is_rejected_by_fence(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    registry: Mapping[str, Registration] = {TestJobKind.BOOM: Registration(handler=boom)}
    job_id = await enqueue_one(db_session, clock, TestJobKind.BOOM)
    sessionmaker = app.state.sessionmaker
    enqueued_run_at = clock.now()

    stale = await claim_next(sessionmaker, clock, LEASE)
    assert stale is not None
    clock.advance(LEASE + timedelta(seconds=1))
    current = await claim_next(sessionmaker, clock, LEASE)
    assert current is not None
    assert (stale.attempt, current.attempt) == (1, 2)

    with structlog.testing.capture_logs() as logs:
        await run_claimed(sessionmaker, stale, registry, clock, worker_options())
        await fail_job(sessionmaker, stale, "late terminal failure", clock=clock, retry_in=None)

    job = await stored_job(app, job_id)
    assert job.status == JobStatus.RUNNING
    assert job.attempts == 2
    assert job.locked_until == clock.now() + LEASE
    assert job.run_at == enqueued_run_at
    assert job.last_error is None
    assert job.finished_at is None
    assert await marker_count(app, marker_id(job_id, "1")) == 0
    lost = [entry for entry in logs if entry["event"] == "job_lease_lost"]
    assert [(entry["job_id"], entry["attempt"]) for entry in lost] == [(str(job_id), 1)] * 2
    assert not [e for e in logs if e["event"] in ("job_failed", "job_retry_scheduled")]

    await fail_job(sessionmaker, current, "current failure", clock=clock, retry_in=None)
    job = await stored_job(app, job_id)
    assert job.status == JobStatus.FAILED
    assert job.last_error == "current failure"


@pytest.mark.parametrize(
    ("retry_in", "expected_status"),
    [(timedelta(seconds=30), JobStatus.QUEUED), (None, JobStatus.FAILED)],
)
async def test_late_outcome_with_same_attempt_is_rejected_after_failure(
    app: FastAPI,
    db_session: AsyncSession,
    clock: FrozenClock,
    retry_in: timedelta | None,
    expected_status: JobStatus,
) -> None:
    job_id = await enqueue_one(db_session, clock, TestJobKind.TRACK)
    sessionmaker = app.state.sessionmaker
    claimed = await claim_next(sessionmaker, clock, LEASE)
    assert claimed is not None
    await fail_job(sessionmaker, claimed, "first failure", clock=clock, retry_in=retry_in)
    recorded = await stored_job(app, job_id)
    assert recorded.status == expected_status

    # Only the status distinguishes these rows from the claim's own: `attempts` is unchanged.
    async with sessionmaker() as session:
        assert await complete_job(session, claimed, clock) is False
        await session.commit()
    await fail_job(sessionmaker, claimed, "second failure", clock=clock, retry_in=None)

    job = await stored_job(app, job_id)
    assert job.status == expected_status
    assert job.attempts == 1
    assert job.last_error == "first failure"
    assert job.run_at == recorded.run_at
    assert job.finished_at == recorded.finished_at


async def test_long_error_is_truncated_to_max_length(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    async def verbose(session: AsyncSession, job: ClaimedJob) -> None:
        raise RuntimeError("x" * (MAX_ERROR_LENGTH * 2))

    registry: Mapping[str, Registration] = {
        TestJobKind.BOOM: Registration(handler=verbose, max_attempts=1)
    }
    job_id = await enqueue_one(db_session, clock, TestJobKind.BOOM)

    assert await run_once(app.state.sessionmaker, registry, clock, worker_options()) is True

    job = await stored_job(app, job_id)
    assert job.status == JobStatus.FAILED
    assert job.last_error is not None
    assert len(job.last_error) == MAX_ERROR_LENGTH
    assert job.last_error.startswith("RuntimeError: xxx")


@pytest.mark.parametrize("handler_timeout", [300, 301])
def test_settings_reject_handler_timeout_not_shorter_than_lease(handler_timeout: int) -> None:
    with pytest.raises(ValidationError, match="must be shorter than job_lease_seconds"):
        Settings(job_lease_seconds=300, job_handler_timeout_seconds=handler_timeout)

    Settings(job_lease_seconds=300, job_handler_timeout_seconds=299)
