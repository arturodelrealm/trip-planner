import asyncio
import contextlib
import random
import signal
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta

import structlog
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Handlers reach only some models, so foreign keys to the rest (for example
# bookings.itinerary_item_id) would not resolve when a handler writes a row.
import app.all_models  # noqa: F401
from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.db import create_engine, create_sessionmaker
from app.core.logging import configure_logging
from app.core.request_context import reset_correlation_id, set_correlation_id
from app.jobs.constants import JobStatus
from app.jobs.models import Job
from app.jobs.registry import build_registry
from app.jobs.service import ClaimedJob, Registration
from app.provider.factory import build_travel_provider

logger = structlog.get_logger(__name__)

MAX_ERROR_LENGTH = 2000


@dataclass(frozen=True)
class WorkerOptions:
    lease: timedelta
    handler_timeout: timedelta
    poll_interval: timedelta
    backoff_base: float
    backoff_cap: float
    default_max_attempts: int
    rand: random.Random


def backoff_delay(attempt: int, *, base: float, cap: float, rand: random.Random) -> timedelta:
    """Exponential backoff with equal jitter: between half and all of the capped delay, so
    retries of many jobs that failed together spread out but never come back immediately."""
    return timedelta(seconds=min(cap, base * 2 ** (attempt - 1)) * rand.uniform(0.5, 1.0))


async def claim_next(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, lease: timedelta
) -> ClaimedJob | None:
    """Claims one due job, or one whose lease expired, and commits at once so no row lock is
    held while the handler runs; from then on the lease and `attempts` protect the job."""
    now = clock.now()
    due = (
        select(Job.id)
        .where(
            or_(
                and_(Job.status == JobStatus.QUEUED, Job.run_at <= now),
                and_(Job.status == JobStatus.RUNNING, Job.locked_until < now),
            )
        )
        .order_by(Job.run_at)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    claim = (
        update(Job)
        .where(Job.id == due)
        .values(
            status=JobStatus.RUNNING,
            locked_until=now + lease,
            attempts=Job.attempts + 1,
            updated_at=now,
        )
        .returning(Job.id, Job.kind, Job.payload, Job.attempts, Job.correlation_id)
        .execution_options(synchronize_session=False)
    )
    async with sessionmaker() as session, session.begin():
        row = (await session.execute(claim)).one_or_none()
    if row is None:
        return None
    return ClaimedJob(
        id=row.id,
        kind=row.kind,
        payload=row.payload,
        attempt=row.attempts,
        correlation_id=row.correlation_id,
    )


async def complete_job(session: AsyncSession, job: ClaimedJob, clock: Clock) -> bool:
    """Marks the job succeeded only if this claim still owns it; does not commit."""
    now = clock.now()
    completed = await session.execute(
        update(Job)
        .where(
            Job.id == job.id,
            Job.status == JobStatus.RUNNING,
            Job.attempts == job.attempt,
        )
        .values(status=JobStatus.SUCCEEDED, finished_at=now, locked_until=None, updated_at=now)
        .returning(Job.id)
        .execution_options(synchronize_session=False)
    )
    return completed.scalar_one_or_none() is not None


async def fail_job(
    sessionmaker: async_sessionmaker[AsyncSession],
    job: ClaimedJob,
    error: str,
    *,
    clock: Clock,
    retry_in: timedelta | None,
) -> None:
    """Records a failed run in its own transaction: queued again after `retry_in`, or
    terminally failed when it is None. Fenced like completion, so a run that lost its lease
    cannot overwrite the state of a newer claim."""
    now = clock.now()
    if retry_in is None:
        outcome = {"status": JobStatus.FAILED, "finished_at": now}
    else:
        outcome = {"status": JobStatus.QUEUED, "run_at": now + retry_in}
    async with sessionmaker() as session, session.begin():
        failed = await session.execute(
            update(Job)
            .where(
                Job.id == job.id,
                Job.status == JobStatus.RUNNING,
                Job.attempts == job.attempt,
            )
            .values(
                **outcome,
                locked_until=None,
                last_error=error[:MAX_ERROR_LENGTH],
                updated_at=now,
            )
            .returning(Job.id)
            .execution_options(synchronize_session=False)
        )
        recorded = failed.scalar_one_or_none() is not None
    if not recorded:
        logger.warning("job_lease_lost", job_id=str(job.id), attempt=job.attempt)
    elif retry_in is None:
        logger.warning("job_failed", error=error[:MAX_ERROR_LENGTH])
    else:
        logger.info(
            "job_retry_scheduled",
            error=error[:MAX_ERROR_LENGTH],
            run_at=(now + retry_in).isoformat(),
        )


async def run_claimed(
    sessionmaker: async_sessionmaker[AsyncSession],
    job: ClaimedJob,
    registry: Mapping[str, Registration],
    clock: Clock,
    options: WorkerOptions,
) -> None:
    """Runs one claimed job with the enqueuing request's correlation id restored, so the run's
    log lines and any job its handler enqueues trace back to that request."""
    correlation_token = set_correlation_id(job.correlation_id)
    try:
        with structlog.contextvars.bound_contextvars(
            correlation_id=job.correlation_id,
            job_id=str(job.id),
            job_kind=job.kind,
            attempt=job.attempt,
        ):
            await _run_claimed(sessionmaker, job, registry, clock, options)
    finally:
        reset_correlation_id(correlation_token)


async def _run_claimed(
    sessionmaker: async_sessionmaker[AsyncSession],
    job: ClaimedJob,
    registry: Mapping[str, Registration],
    clock: Clock,
    options: WorkerOptions,
) -> None:
    logger.info("job_started")
    registration = registry.get(job.kind)
    if registration is None:
        await fail_job(
            sessionmaker, job, f"unknown job kind: {job.kind}", clock=clock, retry_in=None
        )
        return
    max_attempts = (
        options.default_max_attempts
        if registration.max_attempts is None
        else registration.max_attempts
    )
    # Attempts are counted at claim time, so a job that crashed the worker on every run
    # arrives here past its limit and must not run again.
    if job.attempt > max_attempts:
        await fail_job(
            sessionmaker,
            job,
            f"attempts exhausted: {max_attempts} runs ended without completing",
            clock=clock,
            retry_in=None,
        )
        return
    async with sessionmaker() as session:
        try:
            # Ending the handler well inside the lease keeps another worker from reclaiming
            # the job while this run is still going.
            async with asyncio.timeout(options.handler_timeout.total_seconds()):
                await registration.handler(session, job)
            # The handler's writes land only together with the completion, so a run that lost
            # its lease to another worker leaves no trace in the database.
            if await complete_job(session, job, clock):
                await session.commit()
                logger.info("job_succeeded")
            else:
                await session.rollback()
                logger.warning("job_lease_lost", job_id=str(job.id), attempt=job.attempt)
            return
        # CancelledError is deliberately not caught: a hard stop leaves the job running, and
        # its lease expiry hands it to the next claim.
        except Exception as exc:
            await session.rollback()
            error = f"{type(exc).__name__}: {exc}"
    retry_in = None
    if job.attempt < max_attempts:
        retry_in = backoff_delay(
            job.attempt, base=options.backoff_base, cap=options.backoff_cap, rand=options.rand
        )
    await fail_job(sessionmaker, job, error, clock=clock, retry_in=retry_in)


async def run_once(
    sessionmaker: async_sessionmaker[AsyncSession],
    registry: Mapping[str, Registration],
    clock: Clock,
    options: WorkerOptions,
) -> bool:
    job = await claim_next(sessionmaker, clock, options.lease)
    if job is None:
        return False
    await run_claimed(sessionmaker, job, registry, clock, options)
    return True


async def run_worker(
    sessionmaker: async_sessionmaker[AsyncSession],
    registry: Mapping[str, Registration],
    clock: Clock,
    options: WorkerOptions,
    *,
    stop: asyncio.Event,
) -> None:
    """Runs jobs one at a time until `stop` is set. `stop` is checked before every claim, so
    the job in progress finishes but no new one starts."""
    while not stop.is_set():
        if await run_once(sessionmaker, registry, clock, options):
            continue
        # Waiting on `stop` rather than sleeping makes shutdown while idle immediate.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), options.poll_interval.total_seconds())


async def main() -> None:
    settings = Settings()
    configure_logging(settings)
    engine = create_engine(settings.database_url)
    options = WorkerOptions(
        lease=timedelta(seconds=settings.job_lease_seconds),
        handler_timeout=timedelta(seconds=settings.job_handler_timeout_seconds),
        poll_interval=timedelta(seconds=settings.worker_poll_interval_seconds),
        backoff_base=settings.job_backoff_base_seconds,
        backoff_cap=settings.job_backoff_max_seconds,
        default_max_attempts=settings.job_max_attempts,
        rand=random.Random(),  # noqa: S311 - retry jitter, not security-sensitive
    )
    stop = asyncio.Event()
    # As PID 1 in a container the process ignores SIGTERM unless it installs a handler, and
    # would only die by SIGKILL at the end of the grace period.
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    clock = SystemClock()
    provider, close_provider = build_travel_provider(settings)
    logger.info("worker_started")
    try:
        await run_worker(
            create_sessionmaker(engine),
            build_registry(settings, provider, clock),
            clock,
            options,
            stop=stop,
        )
    except Exception:
        # Compose restarts the process; a job in flight is recovered when its lease expires.
        logger.exception("worker_crashed")
        raise
    finally:
        await close_provider()
        await engine.dispose()
    logger.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(main())
