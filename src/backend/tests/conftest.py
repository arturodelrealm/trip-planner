import asyncio
import hashlib
import os
import random
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.all_models import Base
from app.auth.models import User
from app.bookings.constants import BookingStatus
from app.bookings.models import Booking
from app.core.config import Settings
from app.documents.constants import DocumentStatus
from app.documents.models import Document
from app.documents.storage import LocalDocumentStorage
from app.itinerary.models import ItineraryItem
from app.jobs.models import Job
from app.jobs.service import enqueue_job
from app.jobs.worker import WorkerOptions
from app.main import create_app
from app.provider.interface import Offer
from app.provider.snapshot import dump_offer
from app.seed import seed_users
from app.trips.constants import TripEventKind, TripRole
from app.trips.models import Trip, TripEvent, TripMember

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://travel:travel@localhost:5442/travel_test"
)
SESSION_TTL = timedelta(hours=1)
JITTER_SEED = 7
# The task runner starts a dedicated mock for the tests; never the running stack's mock.
PROVIDER_TEST_BASE_URL = os.environ.get("PROVIDER_TEST_BASE_URL", "http://localhost:4010")
PROVIDER_TOKEN = os.environ.get("PROVIDER_TOKEN", "travel-demo-token")


class FrozenClock:
    def __init__(self, now: datetime) -> None:
        self.current = now

    def now(self) -> datetime:
        return self.current

    def advance(self, delta: timedelta) -> None:
        self.current += delta


def marker_id(job_id: uuid.UUID, tag: str = "") -> uuid.UUID:
    return uuid.uuid5(job_id, tag)


async def write_marker(session: AsyncSession, marker: uuid.UUID) -> None:
    """A job handler's idempotent side effect: an upsert keyed by the marker id
    into an existing table."""
    await session.execute(
        insert(User)
        .values(
            id=marker,
            username=f"marker-{marker.hex}",
            display_name="Job marker",
            password_hash="-",
        )
        .on_conflict_do_nothing(index_elements=[User.id])
    )


async def enqueue_one(db_session: AsyncSession, clock: FrozenClock, kind: StrEnum) -> uuid.UUID:
    job = await enqueue_job(db_session, kind, {}, clock=clock)
    await db_session.commit()
    return job.id


async def stored_job(app: FastAPI, job_id: uuid.UUID) -> Job:
    async with app.state.sessionmaker() as fresh:
        job: Job | None = await fresh.get(Job, job_id)
    assert job is not None
    return job


async def marker_count(app: FastAPI, marker: uuid.UUID) -> int:
    async with app.state.sessionmaker() as fresh:
        return await fresh.scalar(select(func.count()).where(User.id == marker)) or 0


def worker_options(**overrides: Any) -> WorkerOptions:
    """Worker tuning with the production defaults; the seeded jitter source keeps backoff
    deterministic, so tests can recompute the exact delay with `random.Random(JITTER_SEED)`."""
    options: dict[str, Any] = {
        "lease": timedelta(seconds=300),
        "handler_timeout": timedelta(seconds=240),
        "poll_interval": timedelta(seconds=1),
        "backoff_base": 2.0,
        "backoff_cap": 300.0,
        "default_max_attempts": 5,
        "rand": random.Random(JITTER_SEED),  # noqa: S311 - test jitter, not security-sensitive
    }
    return WorkerOptions(**(options | overrides))


@pytest.fixture(scope="session")
def migrated_database_url() -> str:
    """Brings the test database to the latest migration once per run, through the
    same Alembic path used in deployment."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(config, "head")
    return TEST_DATABASE_URL


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(datetime(2030, 6, 1, 12, 0, tzinfo=UTC))


@pytest.fixture
async def app(migrated_database_url: str, clock: FrozenClock) -> AsyncIterator[FastAPI]:
    application = create_app(make_settings(migrated_database_url))
    application.state.clock = clock
    tables = ", ".join(table.name for table in reversed(Base.metadata.sorted_tables))
    async with application.state.engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield application
    await application.state.close_travel_provider()
    await application.state.engine.dispose()


def make_settings(database_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": database_url,
        "session_ttl_hours": int(SESSION_TTL.total_seconds() // 3600),
        "log_json": False,
        "provider_base_url": f"{PROVIDER_TEST_BASE_URL}/v1",
        "provider_token": SecretStr(PROVIDER_TOKEN),
    }
    return Settings(**(values | overrides))


class MockControl:
    """Test-only access to the mock's `/_control` endpoints, outside the contract."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def call(self, method: str, path: str, json: Any = None) -> None:
        response = await self._client.request(method, f"/_control/{path}", json=json)
        assert response.is_success, response.text

    async def reset(self) -> None:
        await self.call("POST", "reset")


@pytest.fixture
async def mock_control() -> AsyncIterator[MockControl]:
    """Resets the test mock before and after the test, so control changes never leak."""
    async with httpx.AsyncClient(base_url=PROVIDER_TEST_BASE_URL, timeout=10) as http_client:
        control = MockControl(http_client)
        await control.reset()
        yield control
        await control.reset()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture
async def db_session(app: FastAPI) -> AsyncIterator[AsyncSession]:
    async with app.state.sessionmaker() as session:
        yield session


# Minimal-cost Argon2id for fixture users: production cost would add about 0.1 s per hash
# and per login to every test. Logins still go through the real endpoint and verifier,
# which read the cost from the stored hash; test_seed covers the seed at production cost.
_fixture_password_hasher = PasswordHash(
    (Argon2Hasher(time_cost=1, memory_cost=1024, parallelism=1),)
)


@pytest.fixture
async def demo_users(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.seed.hash_password", _fixture_password_hasher.hash)
    await seed_users(db_session)


async def login_token(client: httpx.AsyncClient, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    token: str = response.json()["access_token"]
    return token


async def auth_headers(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    """Signs in a demo user (password `<username>-demo`) and returns bearer headers."""
    return {"Authorization": f"Bearer {await login_token(client, username, f'{username}-demo')}"}


@dataclass(frozen=True)
class SharedTrip:
    """A trip the organizer created, shared with `editor` and `viewer`; `outsider` has no
    membership."""

    id: str
    user_ids: dict[str, str]


@pytest.fixture
async def shared_trip(
    demo_users: None, client: httpx.AsyncClient, db_session: AsyncSession
) -> SharedTrip:
    response = await client.post(
        "/trips", json=trip_payload(), headers=await auth_headers(client, "organizer")
    )
    assert response.status_code == 201, response.text
    trip_id = response.json()["id"]
    users = {user.username: user.id for user in await db_session.scalars(select(User))}
    db_session.add_all(
        [
            TripMember(trip_id=uuid.UUID(trip_id), user_id=users["editor"], role=TripRole.EDITOR),
            TripMember(trip_id=uuid.UUID(trip_id), user_id=users["viewer"], role=TripRole.VIEWER),
        ]
    )
    await db_session.commit()
    return SharedTrip(id=trip_id, user_ids={name: str(user_id) for name, user_id in users.items()})


@dataclass(frozen=True)
class TripState:
    version: int
    roles: dict[str, TripRole]
    events: list[tuple[TripEventKind, int, dict[str, Any]]]
    # Offer ids of the itinerary, in schedule order.
    items: list[str]


async def trip_state(db_session: AsyncSession, trip_id: str) -> TripState:
    """What the database holds for the trip, to assert that a write did or did not land."""
    trip_uuid = uuid.UUID(trip_id)
    version = (
        await db_session.execute(select(Trip.version).where(Trip.id == trip_uuid))
    ).scalar_one()
    roles = await db_session.execute(
        select(User.username, TripMember.role)
        .join(TripMember, TripMember.user_id == User.id)
        .where(TripMember.trip_id == trip_uuid)
    )
    events = await db_session.execute(
        select(TripEvent.kind, TripEvent.trip_version, TripEvent.payload)
        .where(TripEvent.trip_id == trip_uuid)
        .order_by(TripEvent.id)
    )
    items = await db_session.scalars(
        select(ItineraryItem.offer_id)
        .where(ItineraryItem.trip_id == trip_uuid)
        .order_by(ItineraryItem.starts_at, ItineraryItem.ends_at, ItineraryItem.id)
    )
    return TripState(
        version=version,
        roles={username: role for username, role in roles},
        events=[(kind, trip_version, payload) for kind, trip_version, payload in events],
        items=list(items),
    )


async def insert_item(
    db_session: AsyncSession, trip_id: str, offer: Offer, quoted_at: datetime
) -> str:
    """Stores an itinerary item directly, without a version bump, to set up a test."""
    item = ItineraryItem(
        trip_id=uuid.UUID(trip_id),
        offer_id=offer.id,
        category=offer.category,
        quote_snapshot=dump_offer(offer),
        quoted_price=offer.price,
        quote_revision=offer.revision,
        valid_until=offer.valid_until,
        starts_at=offer.starts_at,
        ends_at=offer.ends_at,
        quoted_at=quoted_at,
    )
    db_session.add(item)
    await db_session.commit()
    return str(item.id)


async def insert_booking(
    db_session: AsyncSession,
    trip_id: str,
    item_id: str,
    offer: Offer,
    status: BookingStatus,
    created_at: datetime,
) -> str:
    """Stores a booking of the item directly, without a request or job, to set up a test."""
    unique = uuid.uuid4().hex
    booking = Booking(
        trip_id=uuid.UUID(trip_id),
        itinerary_item_id=uuid.UUID(item_id),
        intent_id=uuid.uuid4(),
        offer_id=offer.id,
        client_reference=f"ref-{unique}",
        idempotency_key=f"key-{unique}",
        accepted_offer=dump_offer(offer),
        accepted_price=offer.price,
        accepted_revision=offer.revision,
        status=status,
        created_at=created_at,
        updated_at=created_at,
    )
    db_session.add(booking)
    await db_session.commit()
    return str(booking.id)


@dataclass(frozen=True)
class RowCounts:
    bookings: int
    jobs: int
    trip_events: int


async def row_counts(app: FastAPI) -> RowCounts:
    """Counted in a fresh session, so only committed rows are seen."""
    async with app.state.sessionmaker() as fresh:
        return RowCounts(
            bookings=await fresh.scalar(select(func.count()).select_from(Booking)) or 0,
            jobs=await fresh.scalar(select(func.count()).select_from(Job)) or 0,
            trip_events=await fresh.scalar(select(func.count()).select_from(TripEvent)) or 0,
        )


async def wait_until_blocked(db_session: AsyncSession, count: int) -> None:
    """Waits until `count` other connections are blocked on a lock, so a concurrency test
    proves the writers really overlapped instead of running one after the other."""
    for _ in range(200):
        # Activity statistics are cached per transaction; drop the cache to see changes.
        await db_session.execute(text("SELECT pg_stat_clear_snapshot()"))
        waiting = await db_session.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
        )
        if waiting is not None and waiting >= count:
            return
        await asyncio.sleep(0.025)
    raise AssertionError(f"Expected {count} blocked connections; found {waiting}.")


def trip_payload(**overrides: Any) -> dict[str, Any]:
    return {
        "name": "Lisbon offsite",
        "destinations": ["Lisbon", "Porto"],
        "starts_on": "2030-06-10",
        "ends_on": "2030-06-13",
        "travelers": 3,
        "budget_amount": "2500.00",
    } | overrides


@pytest.fixture
def document_storage(app: FastAPI, tmp_path: Path) -> LocalDocumentStorage:
    """A storage directory of the test's own, used by both the API and test workers."""
    storage = LocalDocumentStorage(tmp_path / "documents")
    app.state.document_storage = storage
    return storage


async def insert_document(
    db_session: AsyncSession,
    trip_id: str,
    actor_id: str,
    status: DocumentStatus,
    created_at: datetime,
    content: bytes | None = None,
) -> str:
    """Stores a document row directly, without a request or job, to set up a test. With
    `content`, the row records that file as written under its storage key."""
    trip_uuid = uuid.UUID(trip_id)
    version = (
        await db_session.execute(select(Trip.version).where(Trip.id == trip_uuid))
    ).scalar_one()
    document = Document(
        id=uuid.uuid4(),
        trip_id=trip_uuid,
        trip_version=version,
        last_event_id=0,
        snapshot={},
        snapshot_at=created_at,
        status=status,
        actor_id=uuid.UUID(actor_id),
        created_at=created_at,
        updated_at=created_at,
    )
    if content is not None:
        document.format = "html"
        document.media_type = "text/html; charset=utf-8"
        document.storage_key = f"{document.id}.html"
        document.sha256 = hashlib.sha256(content).hexdigest()
        document.size_bytes = len(content)
    db_session.add(document)
    await db_session.commit()
    return str(document.id)
