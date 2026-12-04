"""Permission matrix for every trip-scoped route. A new trip-scoped route must add a row
here: `test_every_trip_scoped_route_is_in_the_matrix` fails until it does."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import BookingStatus
from app.core.errors import ErrorCode
from app.documents.constants import DocumentStatus
from app.documents.storage import LocalDocumentStorage
from app.provider.factory import get_travel_provider
from app.provider.interface import Category, SearchQuery
from app.trips.constants import TripRole
from tests.conftest import (
    FrozenClock,
    SharedTrip,
    auth_headers,
    insert_booking,
    insert_document,
    insert_item,
    trip_payload,
    trip_state,
)
from tests.fake_provider import FakeTravelProvider, make_offer


@dataclass(frozen=True)
class TripRoute:
    method: str
    path: str
    min_role: TripRole
    success_status: int
    # Keyword arguments for a valid request, given the user ids of the shared trip.
    request: Callable[[dict[str, str]], dict[str, Any]]

    @property
    def writes(self) -> bool:
        return self.method != "GET"


def _no_request(_: dict[str, str]) -> dict[str, Any]:
    return {}


_QUERY = SearchQuery(
    category=Category.ACTIVITY,
    destination="Lisbon",
    starts_on=date(2030, 6, 11),
    ends_on=date(2030, 6, 11),
    travelers=3,
)
SAVED_OFFER = make_offer(_QUERY, offer_id="saved-offer")
NEW_OFFER = make_offer(_QUERY, offer_id="new-offer")
BOOKED_OFFER = make_offer(_QUERY, offer_id="booked-offer")
DOCUMENT_CONTENT = b"<html>trip</html>"


TRIP_ROUTES = [
    TripRoute("GET", "/trips/{trip_id}", TripRole.VIEWER, 200, _no_request),
    TripRoute(
        "PUT",
        "/trips/{trip_id}",
        TripRole.ORGANIZER,
        200,
        lambda _: {"json": trip_payload(name="Renamed") | {"expected_version": 1}},
    ),
    TripRoute("GET", "/trips/{trip_id}/members", TripRole.VIEWER, 200, _no_request),
    TripRoute(
        "POST",
        "/trips/{trip_id}/members",
        TripRole.ORGANIZER,
        201,
        lambda _: {
            "json": {"username": "outsider", "role": TripRole.VIEWER, "expected_version": 1}
        },
    ),
    TripRoute(
        "PATCH",
        "/trips/{trip_id}/members/{user_id}",
        TripRole.ORGANIZER,
        200,
        lambda users: {
            "user_id": users["viewer"],
            "json": {"role": TripRole.EDITOR, "expected_version": 1},
        },
    ),
    TripRoute(
        "DELETE",
        "/trips/{trip_id}/members/{user_id}",
        TripRole.ORGANIZER,
        200,
        lambda users: {"user_id": users["viewer"], "params": {"expected_version": 1}},
    ),
    TripRoute(
        "POST",
        "/trips/{trip_id}/search",
        TripRole.VIEWER,
        200,
        lambda _: {"json": {"category": "accommodation"}},
    ),
    TripRoute("GET", "/trips/{trip_id}/items", TripRole.VIEWER, 200, _no_request),
    TripRoute(
        "POST",
        "/trips/{trip_id}/items",
        TripRole.EDITOR,
        201,
        lambda _: {"json": {"offer_id": NEW_OFFER.id, "expected_version": 1}},
    ),
    TripRoute(
        "DELETE",
        "/trips/{trip_id}/items/{item_id}",
        TripRole.EDITOR,
        200,
        lambda ids: {"item_id": ids["item_id"], "params": {"expected_version": 1}},
    ),
    TripRoute(
        "POST",
        "/trips/{trip_id}/items/{item_id}/booking-review",
        TripRole.EDITOR,
        200,
        lambda ids: {"item_id": ids["item_id"]},
    ),
    TripRoute(
        "POST",
        "/trips/{trip_id}/bookings",
        TripRole.EDITOR,
        202,
        lambda ids: {
            "json": {
                "intent_id": str(uuid.uuid4()),
                "item_id": ids["item_id"],
                "offer_id": SAVED_OFFER.id,
                "revision": SAVED_OFFER.revision,
                "price": str(SAVED_OFFER.price),
            }
        },
    ),
    TripRoute("GET", "/trips/{trip_id}/bookings", TripRole.VIEWER, 200, _no_request),
    TripRoute(
        "GET",
        "/trips/{trip_id}/bookings/{booking_id}",
        TripRole.VIEWER,
        200,
        lambda ids: {"booking_id": ids["booking_id"]},
    ),
    # The fixture booking is `unknown` with no check scheduled, so "check again" is allowed.
    TripRoute(
        "POST",
        "/trips/{trip_id}/bookings/{booking_id}/check",
        TripRole.EDITOR,
        202,
        lambda ids: {"booking_id": ids["booking_id"]},
    ),
    TripRoute("POST", "/trips/{trip_id}/documents", TripRole.EDITOR, 202, _no_request),
    TripRoute("GET", "/trips/{trip_id}/documents", TripRole.VIEWER, 200, _no_request),
    TripRoute(
        "GET",
        "/trips/{trip_id}/documents/{document_id}",
        TripRole.VIEWER,
        200,
        lambda ids: {"document_id": ids["ready_document_id"]},
    ),
    TripRoute(
        "GET",
        "/trips/{trip_id}/documents/{document_id}/file",
        TripRole.VIEWER,
        200,
        lambda ids: {"document_id": ids["ready_document_id"]},
    ),
    TripRoute(
        "POST",
        "/trips/{trip_id}/documents/{document_id}/retry",
        TripRole.EDITOR,
        202,
        lambda ids: {"document_id": ids["failed_document_id"]},
    ),
]


@pytest.fixture
async def ids(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    clock: FrozenClock,
    document_storage: LocalDocumentStorage,
) -> dict[str, str]:
    """User ids of the shared trip, plus an item already in its itinerary and a booking of
    another item, a ready document with its file, and a failed document. Routes that reach
    the provider get a fake that knows both offers."""
    fake = FakeTravelProvider(offers={offer.id: offer for offer in (SAVED_OFFER, NEW_OFFER)})
    app.dependency_overrides[get_travel_provider] = lambda: fake
    item_id = await insert_item(db_session, shared_trip.id, SAVED_OFFER, clock.now())
    booked_item_id = await insert_item(db_session, shared_trip.id, BOOKED_OFFER, clock.now())
    booking_id = await insert_booking(
        db_session,
        shared_trip.id,
        booked_item_id,
        BOOKED_OFFER,
        BookingStatus.UNKNOWN,
        clock.now(),
    )
    ready_document_id = await insert_document(
        db_session,
        shared_trip.id,
        shared_trip.user_ids["editor"],
        DocumentStatus.READY,
        clock.now(),
        content=DOCUMENT_CONTENT,
    )
    await document_storage.write(f"{ready_document_id}.html", DOCUMENT_CONTENT)
    failed_document_id = await insert_document(
        db_session,
        shared_trip.id,
        shared_trip.user_ids["editor"],
        DocumentStatus.FAILED,
        clock.now(),
    )
    return shared_trip.user_ids | {
        "item_id": item_id,
        "booking_id": booking_id,
        "ready_document_id": ready_document_id,
        "failed_document_id": failed_document_id,
    }


ROLE_OF = {"organizer": TripRole.ORGANIZER, "editor": TripRole.EDITOR, "viewer": TripRole.VIEWER}


async def _call(
    client: httpx.AsyncClient,
    route: TripRoute,
    trip_id: str,
    users: dict[str, str],
    headers: dict[str, str],
) -> httpx.Response:
    request = route.request(users)
    path = route.path.format(
        trip_id=trip_id,
        user_id=request.pop("user_id", ""),
        item_id=request.pop("item_id", ""),
        booking_id=request.pop("booking_id", ""),
        document_id=request.pop("document_id", ""),
    )
    return await client.request(route.method, path, headers=headers, **request)


def _route_id(route: TripRoute) -> str:
    return f"{route.method} {route.path}"


@pytest.mark.parametrize("username", ["organizer", "editor", "viewer", "outsider"])
@pytest.mark.parametrize("route", TRIP_ROUTES, ids=_route_id)
async def test_trip_route_permissions(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    ids: dict[str, str],
    route: TripRoute,
    username: str,
) -> None:
    headers = await auth_headers(client, username)
    before = await trip_state(db_session, shared_trip.id)

    response = await _call(client, route, shared_trip.id, ids, headers)

    role = ROLE_OF.get(username)
    if role is None:
        unknown = await _call(client, route, str(uuid.uuid4()), ids, headers)
        assert response.status_code == unknown.status_code == 404, response.text
        assert response.json() | {"request_id": ""} == unknown.json() | {"request_id": ""}
    elif role.at_least(route.min_role):
        assert response.status_code == route.success_status, response.text
        return
    else:
        assert response.status_code == 403, response.text
        assert response.json()["code"] == ErrorCode.FORBIDDEN
    # A refused request leaves the trip exactly as it was.
    assert await trip_state(db_session, shared_trip.id) == before


@pytest.mark.parametrize("route", TRIP_ROUTES, ids=_route_id)
async def test_trip_routes_require_authentication(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    ids: dict[str, str],
    route: TripRoute,
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _call(client, route, shared_trip.id, ids, headers={})

    assert response.status_code == 401
    assert response.json()["code"] == ErrorCode.NOT_AUTHENTICATED
    assert await trip_state(db_session, shared_trip.id) == before


def test_every_trip_scoped_route_is_in_the_matrix(app: FastAPI) -> None:
    # Walks the routing table rather than the OpenAPI schema, so routes hidden from the
    # schema are checked too.
    served = {
        (method, context.path)
        for context in iter_route_contexts(app.routes)
        if context.path and "{trip_id}" in context.path
        for method in context.methods or ()
    }

    assert served == {(route.method, route.path) for route in TRIP_ROUTES}
