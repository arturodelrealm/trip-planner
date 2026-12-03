from collections.abc import Mapping
from enum import StrEnum

import structlog
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.request_context import (
    current_correlation_id,
    reset_correlation_id,
    set_correlation_id,
)
from app.jobs.constants import JobStatus
from app.jobs.models import Job
from app.jobs.service import ClaimedJob, Registration, enqueue_job
from app.jobs.worker import run_once
from tests.conftest import FrozenClock, enqueue_one, stored_job, worker_options

CORRELATION_ID = "req-4f1c9a"
RUN_KEYS = ("correlation_id", "job_id", "job_kind", "attempt")

logger = structlog.get_logger(__name__)


class TestJobKind(StrEnum):
    __test__ = False

    LOG = "test_log"
    FOLLOW_UP = "test_follow_up"
    PARENT = "test_parent"


async def log_from_handler(session: AsyncSession, job: ClaimedJob) -> None:
    logger.info("handler_ran")


async def test_job_run_logs_carry_enqueuing_correlation_id(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    registry: Mapping[str, Registration] = {TestJobKind.LOG: Registration(handler=log_from_handler)}
    token = set_correlation_id(CORRELATION_ID)
    try:
        job_id = await enqueue_one(db_session, clock, TestJobKind.LOG)
    finally:
        reset_correlation_id(token)
    assert current_correlation_id() is None

    with structlog.testing.capture_logs(
        processors=[structlog.contextvars.merge_contextvars]
    ) as logs:
        assert await run_once(app.state.sessionmaker, registry, clock, worker_options()) is True

    assert (await stored_job(app, job_id)).status == JobStatus.SUCCEEDED
    assert [entry["event"] for entry in logs] == ["job_started", "handler_ran", "job_succeeded"]
    for entry in logs:
        assert {key: entry[key] for key in RUN_KEYS} == {
            "correlation_id": CORRELATION_ID,
            "job_id": str(job_id),
            "job_kind": TestJobKind.LOG,
            "attempt": 1,
        }
    assert current_correlation_id() is None
    assert not set(structlog.contextvars.get_contextvars()) & set(RUN_KEYS)


async def test_job_enqueued_by_handler_inherits_correlation_id(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    async def enqueue_follow_up(session: AsyncSession, job: ClaimedJob) -> None:
        await enqueue_job(session, TestJobKind.FOLLOW_UP, {"parent_id": str(job.id)}, clock=clock)

    registry: Mapping[str, Registration] = {
        TestJobKind.PARENT: Registration(handler=enqueue_follow_up)
    }
    token = set_correlation_id(CORRELATION_ID)
    try:
        parent_id = await enqueue_one(db_session, clock, TestJobKind.PARENT)
    finally:
        reset_correlation_id(token)

    assert await run_once(app.state.sessionmaker, registry, clock, worker_options()) is True

    async with app.state.sessionmaker() as fresh:
        follow_up = (
            await fresh.execute(select(Job).where(Job.kind == TestJobKind.FOLLOW_UP))
        ).scalar_one()
    assert follow_up.payload == {"parent_id": str(parent_id)}
    assert follow_up.correlation_id == CORRELATION_ID
