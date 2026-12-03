import asyncio
import uuid
from datetime import datetime, timedelta
from enum import StrEnum

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.db import create_sessionmaker
from app.jobs.constants import JobStatus
from app.jobs.models import Job
from app.jobs.service import enqueue_job
from app.jobs.worker import claim_next
from tests.conftest import FrozenClock

LEASE = timedelta(seconds=300)


class TestJobKind(StrEnum):
    __test__ = False

    NOTIFY = "test_notify"


async def enqueue(
    db_session: AsyncSession, clock: FrozenClock, count: int, run_at: datetime | None = None
) -> list[uuid.UUID]:
    jobs = [
        await enqueue_job(db_session, TestJobKind.NOTIFY, {"n": n}, clock=clock, run_at=run_at)
        for n in range(count)
    ]
    await db_session.commit()
    return [job.id for job in jobs]


async def test_parallel_claimers_never_share_a_job(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    enqueued = await enqueue(db_session, clock, 20)
    sessionmaker: async_sessionmaker[AsyncSession] = app.state.sessionmaker

    async def claimer() -> list[uuid.UUID]:
        claimed = []
        while (job := await claim_next(sessionmaker, clock, LEASE)) is not None:
            claimed.append(job.id)
        return claimed

    results = await asyncio.gather(*(claimer() for _ in range(8)))

    claimed = [job_id for result in results for job_id in result]
    assert len(claimed) == len(set(claimed))
    assert set(claimed) == set(enqueued)
    rows = (await db_session.scalars(select(Job))).all()
    assert len(rows) == 20
    for row in rows:
        assert row.status == JobStatus.RUNNING
        assert row.attempts == 1
        assert row.locked_until == clock.now() + LEASE


async def test_skip_locked_does_not_block_or_double_claim(
    app: FastAPI,
    migrated_database_url: str,
    db_session: AsyncSession,
    clock: FrozenClock,
) -> None:
    [only] = await enqueue(db_session, clock, 1)
    # Claimer B fails with a lock timeout instead of waiting, so a blocking claim cannot pass.
    engine_b = create_async_engine(
        migrated_database_url, connect_args={"server_settings": {"lock_timeout": "500ms"}}
    )
    sessionmaker_b = create_sessionmaker(engine_b)
    try:
        async with app.state.sessionmaker() as session_a, session_a.begin():
            locked = await session_a.scalar(select(Job.id).where(Job.id == only).with_for_update())
            assert locked == only

            assert await claim_next(sessionmaker_b, clock, LEASE) is None

            [other] = await enqueue(db_session, clock, 1)
            claimed = await claim_next(sessionmaker_b, clock, LEASE)
            assert claimed is not None
            assert claimed.id == other
            assert await claim_next(sessionmaker_b, clock, LEASE) is None
    finally:
        await engine_b.dispose()

    async with app.state.sessionmaker() as fresh:
        untouched = await fresh.get(Job, only)
        assert untouched is not None
        assert untouched.status == JobStatus.QUEUED
        assert untouched.attempts == 0


async def test_not_claimable_before_run_at(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    run_at = clock.now() + timedelta(minutes=10)
    [job_id] = await enqueue(db_session, clock, 1, run_at=run_at)

    assert await claim_next(app.state.sessionmaker, clock, LEASE) is None
    clock.advance(timedelta(minutes=10) - timedelta(microseconds=1))
    assert await claim_next(app.state.sessionmaker, clock, LEASE) is None
    clock.advance(timedelta(microseconds=1))
    claimed = await claim_next(app.state.sessionmaker, clock, LEASE)
    assert claimed is not None
    assert claimed.id == job_id
    assert claimed.attempt == 1
