import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.all_models import Base
from app.auth.models import User
from app.core.clock import get_clock
from app.core.config import Settings
from app.main import create_app
from app.seed import seed_users
from app.trips.constants import TripEventKind, TripRole
from app.trips.models import Trip, TripEvent, TripMember

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://travel:travel@localhost:5442/travel_test"
)
SESSION_TTL = timedelta(hours=1)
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
    application.dependency_overrides[get_clock] = lambda: clock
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


@pytest.fixture
async def demo_users(db_session: AsyncSession) -> None:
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
    return TripState(
        version=version,
        roles={username: role for username, role in roles},
        events=[(kind, trip_version, payload) for kind, trip_version, payload in events],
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
