"""Permission matrix for every trip-scoped route. A new trip-scoped route must add a row
here: `test_every_trip_scoped_route_is_in_the_matrix` fails until it does."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ErrorCode
from app.trips.constants import TripRole
from tests.conftest import SharedTrip, auth_headers, trip_state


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


TRIP_ROUTES = [
    TripRoute("GET", "/trips/{trip_id}", TripRole.VIEWER, 200, _no_request),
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
]

ROLE_OF = {"organizer": TripRole.ORGANIZER, "editor": TripRole.EDITOR, "viewer": TripRole.VIEWER}


async def _call(
    client: httpx.AsyncClient,
    route: TripRoute,
    trip_id: str,
    users: dict[str, str],
    headers: dict[str, str],
) -> httpx.Response:
    request = route.request(users)
    path = route.path.format(trip_id=trip_id, user_id=request.pop("user_id", ""))
    return await client.request(route.method, path, headers=headers, **request)


def _route_id(route: TripRoute) -> str:
    return f"{route.method} {route.path}"


@pytest.mark.parametrize("username", ["organizer", "editor", "viewer", "outsider"])
@pytest.mark.parametrize("route", TRIP_ROUTES, ids=_route_id)
async def test_trip_route_permissions(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    route: TripRoute,
    username: str,
) -> None:
    headers = await auth_headers(client, username)
    before = await trip_state(db_session, shared_trip.id)

    response = await _call(client, route, shared_trip.id, shared_trip.user_ids, headers)

    role = ROLE_OF.get(username)
    if role is None:
        unknown = await _call(client, route, str(uuid.uuid4()), shared_trip.user_ids, headers)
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
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip, route: TripRoute
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _call(client, route, shared_trip.id, shared_trip.user_ids, headers={})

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
