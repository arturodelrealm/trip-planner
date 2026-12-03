import asyncio
import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ErrorCode
from app.trips.constants import TripEventKind, TripRole
from app.trips.models import Trip, TripMember
from tests.conftest import SharedTrip, auth_headers, trip_state, wait_until_blocked


async def _patch(
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    username: str,
    body: dict[str, Any],
    as_user: str = "organizer",
    trip_id: str | None = None,
    user_id: str | None = None,
) -> httpx.Response:
    return await client.patch(
        f"/trips/{trip_id or shared_trip.id}/members/{user_id or shared_trip.user_ids[username]}",
        json=body,
        headers=await auth_headers(client, as_user),
    )


async def _delete(
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    username: str,
    version: int | None = 1,
    as_user: str = "organizer",
    trip_id: str | None = None,
    user_id: str | None = None,
) -> httpx.Response:
    return await client.delete(
        f"/trips/{trip_id or shared_trip.id}/members/{user_id or shared_trip.user_ids[username]}",
        params={} if version is None else {"expected_version": version},
        headers=await auth_headers(client, as_user),
    )


def _roles(response: httpx.Response) -> dict[str, str]:
    return {m["username"]: m["role"] for m in response.json()["members"]}


async def test_organizer_changes_viewer_to_editor_and_back(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    promoted = await _patch(
        client, shared_trip, "viewer", {"role": TripRole.EDITOR, "expected_version": 1}
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["trip_version"] == 2
    assert _roles(promoted)["viewer"] == TripRole.EDITOR
    as_viewer = await client.get(
        f"/trips/{shared_trip.id}", headers=await auth_headers(client, "viewer")
    )
    assert as_viewer.json()["role"] == TripRole.EDITOR

    demoted = await _patch(
        client, shared_trip, "viewer", {"role": TripRole.VIEWER, "expected_version": 2}
    )
    assert demoted.status_code == 200, demoted.text
    assert _roles(demoted)["viewer"] == TripRole.VIEWER
    as_viewer = await client.get(
        f"/trips/{shared_trip.id}", headers=await auth_headers(client, "viewer")
    )
    assert as_viewer.json()["role"] == TripRole.VIEWER

    state = await trip_state(db_session, shared_trip.id)
    viewer_id = shared_trip.user_ids["viewer"]
    assert state.version == 3
    assert state.events[-2:] == [
        (
            TripEventKind.MEMBER_ROLE_CHANGED,
            2,
            {
                "user_id": viewer_id,
                "username": "viewer",
                "role": TripRole.EDITOR,
                "previous_role": TripRole.VIEWER,
            },
        ),
        (
            TripEventKind.MEMBER_ROLE_CHANGED,
            3,
            {
                "user_id": viewer_id,
                "username": "viewer",
                "role": TripRole.VIEWER,
                "previous_role": TripRole.EDITOR,
            },
        ),
    ]


async def test_organizer_removes_member(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _delete(client, shared_trip, "editor")

    assert response.status_code == 200, response.text
    assert response.json()["trip_version"] == 2
    assert "editor" not in _roles(response)
    after = await trip_state(db_session, shared_trip.id)
    assert "editor" not in after.roles
    assert after.events == [
        *before.events,
        (
            TripEventKind.MEMBER_REMOVED,
            2,
            {
                "user_id": shared_trip.user_ids["editor"],
                "username": "editor",
                "role": TripRole.EDITOR,
            },
        ),
    ]


async def test_removed_member_loses_access_with_existing_token(
    client: httpx.AsyncClient, shared_trip: SharedTrip
) -> None:
    viewer = await auth_headers(client, "viewer")
    assert (await client.get(f"/trips/{shared_trip.id}", headers=viewer)).status_code == 200
    unknown = await client.get(f"/trips/{uuid.uuid4()}", headers=viewer)

    assert (await _delete(client, shared_trip, "viewer")).status_code == 200

    for path in (f"/trips/{shared_trip.id}", f"/trips/{shared_trip.id}/members"):
        response = await client.get(path, headers=viewer)
        assert response.status_code == 404, path
        assert response.json() | {"request_id": ""} == unknown.json() | {"request_id": ""}
    listed = await client.get("/trips", headers=viewer)
    assert listed.status_code == 200
    assert listed.json() == []


@pytest.mark.parametrize("as_user", ["viewer", "editor"])
@pytest.mark.parametrize(
    ("method", "target"),
    [("patch", "viewer"), ("patch", "editor"), ("delete", "viewer"), ("delete", "editor")],
)
async def test_viewer_and_editor_cannot_change_or_remove_members(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    as_user: str,
    method: str,
    target: str,
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    if method == "patch":
        response = await _patch(
            client, shared_trip, target, {"role": TripRole.EDITOR, "expected_version": 1}, as_user
        )
    else:
        response = await _delete(client, shared_trip, target, as_user=as_user)

    assert response.status_code == 403
    assert response.json()["code"] == ErrorCode.FORBIDDEN
    assert await trip_state(db_session, shared_trip.id) == before


@pytest.mark.parametrize("method", ["patch", "delete"])
async def test_nonparticipant_patch_and_delete_get_trip_404(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip, method: str
) -> None:
    before = await trip_state(db_session, shared_trip.id)
    unknown_trip = await client.get(
        f"/trips/{uuid.uuid4()}", headers=await auth_headers(client, "outsider")
    )

    for trip_id in (shared_trip.id, str(uuid.uuid4())):
        if method == "patch":
            response = await _patch(
                client,
                shared_trip,
                "viewer",
                {"role": TripRole.EDITOR, "expected_version": 1},
                as_user="outsider",
                trip_id=trip_id,
            )
        else:
            response = await _delete(
                client, shared_trip, "viewer", as_user="outsider", trip_id=trip_id
            )
        assert response.status_code == 404
        assert response.json() | {"request_id": ""} == unknown_trip.json() | {"request_id": ""}
    assert await trip_state(db_session, shared_trip.id) == before


async def test_organizer_membership_cannot_be_changed_or_removed(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    patched = await _patch(
        client, shared_trip, "organizer", {"role": TripRole.VIEWER, "expected_version": 1}
    )
    deleted = await _delete(client, shared_trip, "organizer")

    for response in (patched, deleted):
        assert response.status_code == 409
        assert response.json()["code"] == ErrorCode.ORGANIZER_MEMBERSHIP_LOCKED
    assert await trip_state(db_session, shared_trip.id) == before


@pytest.mark.parametrize(
    "body",
    [
        {"role": TripRole.ORGANIZER, "expected_version": 1},
        {"role": TripRole.EDITOR},
        {"role": TripRole.EDITOR, "expected_version": 1, "username": "outsider"},
    ],
    ids=["organizer-role", "missing-version", "extra-field"],
)
async def test_granting_organizer_by_patch_or_an_invalid_body_is_rejected(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    body: dict[str, Any],
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _patch(client, shared_trip, "editor", body)

    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.VALIDATION_ERROR
    assert await trip_state(db_session, shared_trip.id) == before


@pytest.mark.parametrize("method", ["patch", "delete"])
async def test_target_not_a_member_is_member_not_found(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip, method: str
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    for user_id in (shared_trip.user_ids["outsider"], str(uuid.uuid4())):
        if method == "patch":
            response = await _patch(
                client,
                shared_trip,
                "outsider",
                {"role": TripRole.EDITOR, "expected_version": 1},
                user_id=user_id,
            )
        else:
            response = await _delete(client, shared_trip, "outsider", user_id=user_id)
        assert response.status_code == 404
        assert response.json()["code"] == ErrorCode.MEMBER_NOT_FOUND
    assert await trip_state(db_session, shared_trip.id) == before


async def test_stale_version_on_patch_and_delete_is_conflict(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    await db_session.execute(
        update(Trip).where(Trip.id == uuid.UUID(shared_trip.id)).values(version=4)
    )
    await db_session.commit()
    before = await trip_state(db_session, shared_trip.id)

    patched = await _patch(
        client, shared_trip, "viewer", {"role": TripRole.EDITOR, "expected_version": 1}
    )
    deleted = await _delete(client, shared_trip, "viewer", version=1)
    missing = await _delete(client, shared_trip, "viewer", version=None)

    for response in (patched, deleted):
        assert response.status_code == 409
        assert response.json()["code"] == ErrorCode.VERSION_CONFLICT
        assert response.json()["details"] == {"current_version": 4}
    assert missing.status_code == 422
    assert await trip_state(db_session, shared_trip.id) == before


async def test_parallel_writes_with_same_version_one_wins(
    app: FastAPI, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = await auth_headers(client, "organizer")
        members = f"/trips/{shared_trip.id}/members"
        # Holding the trip row makes both writers reach their version check before
        # either commits.
        async with app.state.sessionmaker() as holder:
            await holder.execute(
                select(Trip.id)
                .where(Trip.id == uuid.UUID(shared_trip.id))
                .with_for_update(key_share=True)
            )
            requests = asyncio.gather(
                client.patch(
                    f"{members}/{shared_trip.user_ids['editor']}",
                    json={"role": TripRole.VIEWER, "expected_version": 1},
                    headers=headers,
                ),
                client.delete(
                    f"{members}/{shared_trip.user_ids['viewer']}",
                    params={"expected_version": 1},
                    headers=headers,
                ),
            )
            await wait_until_blocked(db_session, 2)
            await holder.rollback()
        responses = await requests

    assert sorted(r.status_code for r in responses) == [200, 409], [r.text for r in responses]
    conflict = next(r for r in responses if r.status_code == 409)
    assert conflict.json()["code"] == ErrorCode.VERSION_CONFLICT
    state = await trip_state(db_session, shared_trip.id)
    assert state.version == 2
    member_events = [kind for kind, _, _ in state.events if kind != TripEventKind.TRIP_CREATED]
    assert len(member_events) == 1
    # Exactly one of the two changes landed.
    patched = state.roles.get("editor") == TripRole.VIEWER and "viewer" in state.roles
    deleted = state.roles.get("editor") == TripRole.EDITOR and "viewer" not in state.roles
    assert patched != deleted


async def test_patch_to_the_current_role_is_a_recorded_write(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _patch(
        client, shared_trip, "editor", {"role": TripRole.EDITOR, "expected_version": 1}
    )

    assert response.status_code == 200, response.text
    state = await trip_state(db_session, shared_trip.id)
    assert state.version == 2
    assert state.roles["editor"] == TripRole.EDITOR
    assert state.events == [
        *before.events,
        (
            TripEventKind.MEMBER_ROLE_CHANGED,
            2,
            {
                "user_id": shared_trip.user_ids["editor"],
                "username": "editor",
                "role": TripRole.EDITOR,
                "previous_role": TripRole.EDITOR,
            },
        ),
    ]


async def test_editor_cannot_escalate_or_demote_another_editor(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    db_session.add(
        TripMember(
            trip_id=uuid.UUID(shared_trip.id),
            user_id=uuid.UUID(shared_trip.user_ids["outsider"]),
            role=TripRole.EDITOR,
        )
    )
    await db_session.commit()
    before = await trip_state(db_session, shared_trip.id)

    to_organizer = await _patch(
        client, shared_trip, "editor", {"role": TripRole.ORGANIZER, "expected_version": 1}, "editor"
    )
    demote_other = await _patch(
        client, shared_trip, "outsider", {"role": TripRole.VIEWER, "expected_version": 1}, "editor"
    )

    for response in (to_organizer, demote_other):
        assert response.status_code == 403
        assert response.json()["code"] == ErrorCode.FORBIDDEN
    assert await trip_state(db_session, shared_trip.id) == before


async def test_parallel_patch_and_delete_of_the_same_member_never_fail_with_500(
    app: FastAPI, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = await auth_headers(client, "organizer")
        viewer = f"/trips/{shared_trip.id}/members/{shared_trip.user_ids['viewer']}"
        async with app.state.sessionmaker() as holder:
            await holder.execute(
                select(Trip.id)
                .where(Trip.id == uuid.UUID(shared_trip.id))
                .with_for_update(key_share=True)
            )
            # The delete starts first, so a writer that touched the member row before
            # queueing on the trip row would leave the patch updating a deleted row.
            deleting = asyncio.create_task(
                client.delete(viewer, params={"expected_version": 1}, headers=headers)
            )
            await wait_until_blocked(db_session, 1)
            patching = asyncio.create_task(
                client.patch(
                    viewer, json={"role": TripRole.EDITOR, "expected_version": 1}, headers=headers
                )
            )
            await wait_until_blocked(db_session, 2)
            await holder.rollback()
        responses = [await deleting, await patching]

    assert sorted(r.status_code for r in responses) == [200, 409], [r.text for r in responses]
    conflict = next(r for r in responses if r.status_code == 409)
    assert conflict.json()["code"] == ErrorCode.VERSION_CONFLICT
    assert (await trip_state(db_session, shared_trip.id)).version == 2
