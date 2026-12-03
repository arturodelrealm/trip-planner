import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.all_models import Base
from app.core.clock import get_clock
from app.core.config import Settings
from app.main import create_app
from app.seed import seed_users

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://travel:travel@localhost:5442/travel_test"
)
SESSION_TTL = timedelta(hours=1)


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
    settings = Settings(
        database_url=migrated_database_url,
        session_ttl_hours=int(SESSION_TTL.total_seconds() // 3600),
        log_json=False,
    )
    application = create_app(settings)
    application.dependency_overrides[get_clock] = lambda: clock
    tables = ", ".join(table.name for table in reversed(Base.metadata.sorted_tables))
    async with application.state.engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield application
    await application.state.engine.dispose()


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


def trip_payload(**overrides: Any) -> dict[str, Any]:
    return {
        "name": "Lisbon offsite",
        "destinations": ["Lisbon", "Porto"],
        "starts_on": "2030-06-10",
        "ends_on": "2030-06-13",
        "travelers": 3,
        "budget_amount": "2500.00",
    } | overrides
