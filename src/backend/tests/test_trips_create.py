from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ErrorCode
from app.trips.constants import TripEventKind, TripRole
from app.trips.models import Trip, TripDestination, TripEvent, TripMember
from tests.conftest import FrozenClock, login_token

pytestmark = pytest.mark.usefixtures("demo_users")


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
async def organizer_headers(client: httpx.AsyncClient) -> dict[str, str]:
    return {"Authorization": f"Bearer {await login_token(client, 'organizer', 'organizer-demo')}"}


async def _row_counts(db_session: AsyncSession) -> dict[str, int]:
    return {
        model.__tablename__: (await db_session.scalar(select(func.count()).select_from(model))) or 0
        for model in (Trip, TripDestination, TripMember, TripEvent)
    }


async def test_creating_a_trip_saves_it_with_the_creator_as_organizer(
    client: httpx.AsyncClient,
    organizer_headers: dict[str, str],
    db_session: AsyncSession,
    clock: FrozenClock,
) -> None:
    response = await client.post(
        "/trips",
        json=trip_payload(name="  Lisbon offsite ", destinations=[" Lisbon", "Porto  "]),
        headers=organizer_headers,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body == {
        "id": body["id"],
        "name": "Lisbon offsite",
        "destinations": ["Lisbon", "Porto"],
        "starts_on": "2030-06-10",
        "ends_on": "2030-06-13",
        "travelers": 3,
        "budget_amount": "2500.00",
        "currency": "USD",
        "version": 1,
        "role": TripRole.ORGANIZER,
        "created_at": clock.now().isoformat().replace("+00:00", "Z"),
    }

    trip = (await db_session.scalars(select(Trip))).one()
    assert str(trip.id) == body["id"]
    assert trip.version == 1
    assert trip.created_at == clock.now()
    destinations = (
        await db_session.scalars(select(TripDestination).order_by(TripDestination.position))
    ).all()
    assert [(d.position, d.name) for d in destinations] == [(0, "Lisbon"), (1, "Porto")]
    member = (await db_session.scalars(select(TripMember))).one()
    assert member.role == TripRole.ORGANIZER
    event = (await db_session.scalars(select(TripEvent))).one()
    assert (event.kind, event.trip_version, event.actor_id) == (
        TripEventKind.TRIP_CREATED,
        1,
        member.user_id,
    )
    assert event.payload == {"name": "Lisbon offsite"}
    assert event.created_at == clock.now()


async def test_a_same_day_trip_is_accepted(
    client: httpx.AsyncClient, organizer_headers: dict[str, str]
) -> None:
    response = await client.post(
        "/trips",
        json=trip_payload(starts_on="2030-06-10", ends_on="2030-06-10"),
        headers=organizer_headers,
    )
    assert response.status_code == 201, response.text


def _without(key: str) -> dict[str, Any]:
    payload = trip_payload()
    del payload[key]
    return payload


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        (_without("name"), "body.name"),
        (trip_payload(name="   "), "body.name"),
        (trip_payload(destinations=[]), "body.destinations"),
        (trip_payload(destinations=["Lisbon", "  "]), "body.destinations.1"),
        (trip_payload(ends_on="2030-06-09"), "body.ends_on"),
        (trip_payload(travelers=0), "body.travelers"),
        (trip_payload(travelers=21), "body.travelers"),
        (trip_payload(budget_amount="-1.00"), "body.budget_amount"),
        (trip_payload(budget_amount="10.005"), "body.budget_amount"),
        (trip_payload(budget_amount="12345678901.00"), "body.budget_amount"),
        (_without("budget_amount"), "body.budget_amount"),
        (trip_payload(currency="EUR"), "body.currency"),
        (trip_payload(starts_on="2030-13-01"), "body.starts_on"),
    ],
    ids=[
        "missing-name",
        "blank-name",
        "no-destinations",
        "blank-destination",
        "ends-before-start",
        "no-travelers",
        "too-many-travelers",
        "negative-budget",
        "budget-three-decimals",
        "budget-too-large",
        "missing-budget",
        "unknown-field",
        "malformed-date",
    ],
)
async def test_invalid_input_is_rejected_with_field_details_and_nothing_is_saved(
    client: httpx.AsyncClient,
    organizer_headers: dict[str, str],
    db_session: AsyncSession,
    payload: dict[str, Any],
    field: str,
) -> None:
    response = await client.post("/trips", json=payload, headers=organizer_headers)

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == ErrorCode.VALIDATION_ERROR
    fields = {item["field"]: item["message"] for item in body["details"]["fields"]}
    assert field in fields
    assert fields[field]
    assert set((await _row_counts(db_session)).values()) == {0}


@pytest.mark.parametrize(
    ("sent", "returned"),
    [("1234567890.12", "1234567890.12"), (19.99, "19.99"), ("0", "0.00")],
    ids=["max-precision-string", "json-number", "zero"],
)
async def test_budget_round_trips_as_an_exact_decimal(
    client: httpx.AsyncClient,
    organizer_headers: dict[str, str],
    db_session: AsyncSession,
    sent: object,
    returned: str,
) -> None:
    response = await client.post(
        "/trips", json=trip_payload(budget_amount=sent), headers=organizer_headers
    )

    assert response.status_code == 201, response.text
    assert response.json()["budget_amount"] == returned
    stored = await db_session.scalar(select(Trip.budget_amount))
    assert isinstance(stored, Decimal)
    assert stored == Decimal(returned)


async def test_creating_a_trip_requires_a_session(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    response = await client.post("/trips", json=trip_payload())

    assert response.status_code == 401
    assert response.json()["code"] == ErrorCode.NOT_AUTHENTICATED
    assert set((await _row_counts(db_session)).values()) == {0}


async def test_the_response_shows_the_stored_trip_not_the_request(
    client: httpx.AsyncClient, organizer_headers: dict[str, str], db_session: AsyncSession
) -> None:
    # A trigger changes the row on insert; only a response read back from the
    # database can show the change.
    await db_session.execute(
        text(
            "CREATE FUNCTION mark_stored() RETURNS trigger AS $$ "
            "BEGIN NEW.name := NEW.name || ' (stored)'; RETURN NEW; END $$ LANGUAGE plpgsql"
        )
    )
    await db_session.execute(
        text(
            "CREATE TRIGGER mark_stored BEFORE INSERT ON trips "
            "FOR EACH ROW EXECUTE FUNCTION mark_stored()"
        )
    )
    await db_session.commit()
    try:
        response = await client.post("/trips", json=trip_payload(), headers=organizer_headers)
    finally:
        await db_session.execute(text("DROP TRIGGER mark_stored ON trips"))
        await db_session.execute(text("DROP FUNCTION mark_stored()"))
        await db_session.commit()

    assert response.status_code == 201, response.text
    assert response.json()["name"] == "Lisbon offsite (stored)"
