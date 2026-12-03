import asyncio
import uuid
from collections.abc import Mapping
from datetime import timedelta
from enum import StrEnum
from typing import Literal

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.jobs.constants import JobStatus
from app.jobs.registry import build_registry
from app.jobs.service import ClaimedJob, Registration
from app.jobs.worker import run_once, run_worker
from tests.conftest import (
    FrozenClock,
    enqueue_one,
    marker_count,
    marker_id,
    stored_job,
    worker_options,
    write_marker,
)

# Upper bound for waits on events that the code under test must set; never a synchronizing sleep.
WAIT = 5


class TestJobKind(StrEnum):
    __test__ = False

    BLOCK = "test_block"


class BlockingHandler:
    """Writes a marker, signals that the job is running, then waits for the test to open the
    gate, so the test controls exactly when the job is mid-run."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.gate = asyncio.Event()
        self.job_ids: list[uuid.UUID] = []

    async def __call__(self, session: AsyncSession, job: ClaimedJob) -> None:
        self.job_ids.append(job.id)
        await write_marker(session, marker_id(job.id))
        self.started.set()
        await self.gate.wait()


async def test_stop_finishes_current_job_and_claims_no_more(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    handler = BlockingHandler()
    registry: Mapping[str, Registration] = {TestJobKind.BLOCK: Registration(handler=handler)}
    job_ids = {
        await enqueue_one(db_session, clock, TestJobKind.BLOCK),
        await enqueue_one(db_session, clock, TestJobKind.BLOCK),
    }
    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker(app.state.sessionmaker, registry, clock, worker_options(), stop=stop)
    )

    await asyncio.wait_for(handler.started.wait(), WAIT)
    stop.set()
    handler.gate.set()
    await asyncio.wait_for(worker, WAIT)

    [current_id] = handler.job_ids
    [other_id] = job_ids - {current_id}
    current = await stored_job(app, current_id)
    assert current.status == JobStatus.SUCCEEDED
    assert await marker_count(app, marker_id(current_id)) == 1
    other = await stored_job(app, other_id)
    assert other.status == JobStatus.QUEUED
    assert other.attempts == 0


async def test_cancelled_worker_abandons_job_to_lease_expiry(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    handler = BlockingHandler()
    registry: Mapping[str, Registration] = {TestJobKind.BLOCK: Registration(handler=handler)}
    options = worker_options()
    job_id = await enqueue_one(db_session, clock, TestJobKind.BLOCK)
    worker = asyncio.create_task(
        run_worker(app.state.sessionmaker, registry, clock, options, stop=asyncio.Event())
    )

    await asyncio.wait_for(handler.started.wait(), WAIT)
    worker.cancel()
    # The cancellation must propagate: a worker that swallowed it would record a failed attempt
    # instead of leaving the job to its lease.
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(worker, WAIT)

    abandoned = await stored_job(app, job_id)
    assert abandoned.status == JobStatus.RUNNING
    assert abandoned.attempts == 1
    assert abandoned.locked_until == clock.now() + options.lease
    assert abandoned.last_error is None
    assert await marker_count(app, marker_id(job_id)) == 0

    handler.gate.set()
    assert await run_once(app.state.sessionmaker, registry, clock, options) is False
    clock.advance(options.lease + timedelta(seconds=1))
    assert await run_once(app.state.sessionmaker, registry, clock, options) is True

    recovered = await stored_job(app, job_id)
    assert recovered.status == JobStatus.SUCCEEDED
    assert recovered.attempts == 2
    assert recovered.locked_until is None
    assert await marker_count(app, marker_id(job_id)) == 1


class ObservedStop(asyncio.Event):
    """A stop event that reports when the worker starts its idle wait on it."""

    def __init__(self) -> None:
        super().__init__()
        self.waiting = asyncio.Event()

    async def wait(self) -> Literal[True]:
        self.waiting.set()
        return await super().wait()


async def test_idle_worker_stops_promptly(app: FastAPI, clock: FrozenClock) -> None:
    stop = ObservedStop()
    options = worker_options(poll_interval=timedelta(hours=1))
    worker = asyncio.create_task(run_worker(app.state.sessionmaker, {}, clock, options, stop=stop))

    await asyncio.wait_for(stop.waiting.wait(), WAIT)
    stop.set()

    await asyncio.wait_for(worker, 1)


def test_production_registry_is_empty() -> None:
    assert build_registry(Settings()) == {}
