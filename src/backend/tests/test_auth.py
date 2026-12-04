from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthSession
from tests.conftest import SESSION_TTL, FrozenClock, login_token

pytestmark = pytest.mark.usefixtures("demo_users")


async def test_login_with_valid_credentials_returns_a_token_that_authenticates(
    client: httpx.AsyncClient, clock: FrozenClock
) -> None:
    response = await client.post(
        "/auth/login", json={"username": "editor", "password": "editor-demo"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["username"] == "editor"
    assert body["expires_at"] == (clock.now() + SESSION_TTL).isoformat().replace("+00:00", "Z")

    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["username"] == "editor"


async def test_login_username_is_case_insensitive(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/auth/login", json={"username": "  Editor ", "password": "editor-demo"}
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("username", "password"),
    [("editor", "wrong-password"), ("nobody", "editor-demo")],
    ids=["wrong-password", "unknown-user"],
)
async def test_login_failures_return_the_same_error_without_revealing_users(
    client: httpx.AsyncClient, db_session: AsyncSession, username: str, password: str
) -> None:
    response = await client.post("/auth/login", json={"username": username, "password": password})

    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "INVALID_CREDENTIALS"
    assert body["message"] == "Invalid username or password."
    assert body["request_id"] == response.headers["X-Request-ID"]
    assert (await db_session.scalars(select(AuthSession))).all() == []


async def test_login_rejects_incomplete_input_with_field_details(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post("/auth/login", json={"username": ""})

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    fields = {item["field"] for item in body["details"]["fields"]}
    assert fields == {"body.username", "body.password"}


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer not-a-real-token"}, {"Authorization": "Basic abc"}],
    ids=["missing", "unknown-token", "wrong-scheme"],
)
async def test_protected_endpoint_rejects_requests_without_a_valid_session(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    response = await client.get("/auth/me", headers=headers)

    assert response.status_code == 401
    assert response.json()["code"] == "NOT_AUTHENTICATED"
    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_session_expires_after_its_ttl(client: httpx.AsyncClient, clock: FrozenClock) -> None:
    token = await login_token(client, "viewer", "viewer-demo")
    headers = {"Authorization": f"Bearer {token}"}

    clock.advance(SESSION_TTL - timedelta(seconds=1))
    assert (await client.get("/auth/me", headers=headers)).status_code == 200

    clock.advance(timedelta(seconds=1))
    assert (await client.get("/auth/me", headers=headers)).status_code == 401


async def test_logout_revokes_only_the_current_session(client: httpx.AsyncClient) -> None:
    first = await login_token(client, "organizer", "organizer-demo")
    second = await login_token(client, "organizer", "organizer-demo")

    logout = await client.post("/auth/logout", headers={"Authorization": f"Bearer {first}"})

    assert logout.status_code == 204
    assert (
        await client.get("/auth/me", headers={"Authorization": f"Bearer {first}"})
    ).status_code == 401
    assert (
        await client.get("/auth/me", headers={"Authorization": f"Bearer {second}"})
    ).status_code == 200


async def test_session_tokens_are_stored_only_as_hashes(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    token = await login_token(client, "editor", "editor-demo")

    stored = (await db_session.scalars(select(AuthSession.token_hash))).all()

    assert len(stored) == 1
    assert token not in stored[0]
    assert len(stored[0]) == 64


async def test_register_creates_a_user_who_is_signed_in_and_can_log_in_again(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/auth/register", json={"username": "  NewUser ", "password": "a-new-secret"}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["user"]["username"] == "newuser"
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.json()["username"] == "newuser"

    login = await client.post(
        "/auth/login", json={"username": "newuser", "password": "a-new-secret"}
    )
    assert login.status_code == 200


async def test_register_rejects_a_taken_username_ignoring_case(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/auth/register", json={"username": "Editor", "password": "another-secret"}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "USERNAME_TAKEN"
    login = await client.post("/auth/login", json={"username": "editor", "password": "editor-demo"})
    assert login.status_code == 200


async def test_register_rejects_a_blank_username_and_a_short_password(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post("/auth/register", json={"username": "   ", "password": "short"})

    assert response.status_code == 422
    fields = {item["field"] for item in response.json()["details"]["fields"]}
    assert fields == {"body.username", "body.password"}
