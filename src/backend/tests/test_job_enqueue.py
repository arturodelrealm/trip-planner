import uuid
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

import httpx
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
from app.jobs.service import enqueue_job
from app.trips.models import Trip
from tests.conftest import FrozenClock


class TestJobKind(StrEnum):
    __test__ = False

    NOTIFY = "test_notify"


def new_trip(clock: FrozenClock) -> Trip:
    return Trip(
        id=uuid.uuid4(),
        name="Outbox trip",
        starts_on=date(2030, 6, 10),
        ends_on=date(2030, 6, 12),
        travelers=2,
        budget_amount=Decimal("100.00"),
        created_at=clock.now(),
    )


async def test_rollback_discards_caller_row_and_job(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    trip = new_trip(clock)
    db_session.add(trip)
    job = await enqueue_job(db_session, TestJobKind.NOTIFY, {"trip_id": str(trip.id)}, clock=clock)
    await db_session.rollback()

    async with app.state.sessionmaker() as fresh:
        assert await fresh.get(Trip, trip.id) is None
        assert await fresh.get(Job, job.id) is None
        assert (await fresh.scalars(select(Job))).all() == []


async def test_commit_persists_caller_row_and_job(
    app: FastAPI, db_session: AsyncSession, clock: FrozenClock
) -> None:
    trip = new_trip(clock)
    db_session.add(trip)
    payload = {"trip_id": str(trip.id)}
    immediate = await enqueue_job(db_session, TestJobKind.NOTIFY, payload, clock=clock)
    later = clock.now() + timedelta(minutes=5)
    delayed = await enqueue_job(db_session, TestJobKind.NOTIFY, payload, clock=clock, run_at=later)
    await db_session.commit()

    async with app.state.sessionmaker() as fresh:
        assert await fresh.get(Trip, trip.id) is not None
        stored = await fresh.get(Job, immediate.id)
        assert stored is not None
        assert stored.kind == "test_notify"
        assert stored.status == JobStatus.QUEUED
        assert stored.attempts == 0
        assert stored.run_at == clock.now()
        assert stored.locked_until is None
        assert stored.payload == payload
        assert stored.created_at == stored.updated_at == clock.now()
        assert stored.finished_at is None
        stored_delayed = await fresh.get(Job, delayed.id)
        assert stored_delayed is not None
        assert stored_delayed.run_at == later


async def test_enqueue_records_current_correlation_id(
    db_session: AsyncSession, clock: FrozenClock
) -> None:
    token = set_correlation_id("request-abc")
    try:
        inherited = await enqueue_job(db_session, TestJobKind.NOTIFY, {}, clock=clock)
        explicit = await enqueue_job(
            db_session, TestJobKind.NOTIFY, {}, clock=clock, correlation_id="explicit-1"
        )
    finally:
        reset_correlation_id(token)
    without_context = await enqueue_job(db_session, TestJobKind.NOTIFY, {}, clock=clock)
    await db_session.commit()

    assert inherited.correlation_id == "request-abc"
    assert explicit.correlation_id == "explicit-1"
    assert without_context.correlation_id is None


async def test_request_binds_correlation_id_to_request_id_and_clears_it(
    client: httpx.AsyncClient,
) -> None:
    request_id = uuid.uuid4().hex
    with structlog.testing.capture_logs(
        processors=[structlog.contextvars.merge_contextvars]
    ) as logs:
        response = await client.get("/healthz", headers={"X-Request-ID": request_id})

    assert response.status_code == 200
    completed = [entry for entry in logs if entry["event"] == "request_completed"]
    assert len(completed) == 1
    assert completed[0]["request_id"] == request_id
    assert completed[0]["correlation_id"] == request_id
    assert current_correlation_id() is None
    assert "correlation_id" not in structlog.contextvars.get_contextvars()
