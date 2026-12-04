"""Trip documents: a request snapshots the trip and queues rendering in one transaction; the
worker turns a document `ready` only once its file is stored and hashed; later edits never
change an existing document; repeated or concurrent requests create one document; missing or
altered files are detected at download and recovered by regenerating from the snapshot."""

import asyncio
import hashlib
import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import BookingStatus
from app.core.errors import ErrorCode
from app.documents.constants import DOCUMENT_MAX_ATTEMPTS, DocumentFailure, DocumentStatus
from app.documents.handlers import generate_document
from app.documents.models import Document
from app.documents.rendering import DocumentRenderer, HtmlRenderer
from app.documents.schemas import DocumentSnapshot, load_snapshot
from app.documents.storage import LocalDocumentStorage
from app.jobs.constants import JobKind, JobStatus
from app.jobs.models import Job
from app.jobs.service import Registration
from app.jobs.worker import claim_next, run_once
from app.provider.interface import Category, SearchQuery
from app.trips.constants import TripEventKind
from app.trips.service import record_trip_event
from tests.conftest import (
    FrozenClock,
    SharedTrip,
    auth_headers,
    insert_booking,
    insert_item,
    worker_options,
)
from tests.fake_provider import make_offer

LEASE = timedelta(seconds=300)

_QUERY = SearchQuery(
    category=Category.ACCOMMODATION,
    destination="Lisbon",
    starts_on=date(2030, 6, 10),
    ends_on=date(2030, 6, 13),
    travelers=3,
)
HOTEL = make_offer(_QUERY, offer_id="hotel", price="900.10")
TOUR = make_offer(
    replace(_QUERY, category=Category.ACTIVITY, starts_on=date(2030, 6, 11)),
    offer_id="tour",
    price="120.05",
)


class BrokenRenderer:
    format = "broken"
    media_type = "text/plain"
    extension = "txt"

    def render(self, snapshot: DocumentSnapshot) -> bytes:
        raise RuntimeError("template exploded")


def registry(
    storage: LocalDocumentStorage, clock: FrozenClock, renderer: DocumentRenderer | None = None
) -> Mapping[str, Registration]:
    return {
        JobKind.GENERATE_DOCUMENT: Registration(
            handler=partial(
                generate_document,
                renderer=renderer or HtmlRenderer(),
                storage=storage,
                clock=clock,
            ),
            max_attempts=DOCUMENT_MAX_ATTEMPTS,
        )
    }


async def run_worker(
    app: FastAPI,
    storage: LocalDocumentStorage,
    clock: FrozenClock,
    renderer: DocumentRenderer | None = None,
) -> bool:
    return await run_once(
        app.state.sessionmaker, registry(storage, clock, renderer), clock, worker_options()
    )


def documents_path(trip_id: str, *parts: str) -> str:
    return "/".join([f"/trips/{trip_id}/documents", *parts])


async def request_document(
    client: httpx.AsyncClient, trip_id: str, username: str = "editor"
) -> httpx.Response:
    return await client.post(documents_path(trip_id), headers=await auth_headers(client, username))


async def get_document(
    client: httpx.AsyncClient, trip_id: str, document_id: str, username: str = "viewer"
) -> dict[str, object]:
    response = await client.get(
        documents_path(trip_id, document_id), headers=await auth_headers(client, username)
    )
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


async def download(
    client: httpx.AsyncClient, trip_id: str, document_id: str, username: str = "viewer"
) -> httpx.Response:
    return await client.get(
        documents_path(trip_id, document_id, "file"), headers=await auth_headers(client, username)
    )


async def stored_document(app: FastAPI, document_id: str) -> Document:
    async with app.state.sessionmaker() as fresh:
        document: Document | None = await fresh.get(Document, uuid.UUID(document_id))
    assert document is not None
    return document


@pytest.fixture
async def trip_with_items(
    shared_trip: SharedTrip, db_session: AsyncSession, clock: FrozenClock
) -> SharedTrip:
    """The shared trip with a hotel booked and confirmed, and a tour that is only quoted."""
    hotel_id = await insert_item(db_session, shared_trip.id, HOTEL, clock.now())
    await insert_item(db_session, shared_trip.id, TOUR, clock.now())
    await insert_booking(
        db_session, shared_trip.id, hotel_id, HOTEL, BookingStatus.CONFIRMED, clock.now()
    )
    return shared_trip


async def test_request_snapshots_the_trip_and_queues_one_job_before_anything_is_rendered(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    trip_with_items: SharedTrip,
    document_storage: LocalDocumentStorage,
    clock: FrozenClock,
    tmp_path: Path,
) -> None:
    response = await request_document(client, trip_with_items.id)

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == DocumentStatus.QUEUED
    assert body["trip_version"] == 1
    assert body["outdated"] is False
    assert body["sha256"] is None and body["format"] is None
    document = await stored_document(app, body["id"])
    snapshot = load_snapshot(document.snapshot)
    assert snapshot.snapshot_at == clock.now()
    assert [item.offer.id for item in snapshot.itinerary.items] == ["hotel", "tour"]
    assert snapshot.itinerary.budget.confirmed == HOTEL.price
    assert snapshot.itinerary.budget.estimate == TOUR.price
    jobs = (await db_session.scalars(select(Job))).all()
    assert [(job.kind, job.payload) for job in jobs] == [
        (JobKind.GENERATE_DOCUMENT, {"document_id": body["id"]})
    ]
    assert not (tmp_path / "documents").exists()


async def test_worker_marks_ready_only_with_a_stored_file_whose_hash_matches(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_with_items: SharedTrip,
    document_storage: LocalDocumentStorage,
    clock: FrozenClock,
) -> None:
    document_id = (await request_document(client, trip_with_items.id)).json()["id"]

    assert await run_worker(app, document_storage, clock)

    body = await get_document(client, trip_with_items.id, document_id)
    assert body["status"] == DocumentStatus.READY
    assert body["format"] == "html"
    content = await document_storage.read(f"{document_id}.html")
    assert body["sha256"] == hashlib.sha256(content).hexdigest()
    assert body["size_bytes"] == len(content)
    response = await download(client, trip_with_items.id, document_id)
    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"].startswith("text/html")
    assert "attachment" in response.headers["content-disposition"]
    html = content.decode()
    assert "Lisbon offsite" in html
    assert "trip version 1" in html
    assert "Confirmed booking price" in html and "Not booked" in html
    assert "900.10" in html and "120.05" in html and "1020.15" in html


async def test_status_is_generating_while_a_worker_holds_the_job(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_with_items: SharedTrip,
    clock: FrozenClock,
) -> None:
    document_id = (await request_document(client, trip_with_items.id)).json()["id"]

    assert await claim_next(app.state.sessionmaker, clock, LEASE) is not None

    assert (await get_document(client, trip_with_items.id, document_id))["status"] == (
        DocumentStatus.GENERATING
    )
    response = await download(client, trip_with_items.id, document_id)
    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.DOCUMENT_NOT_READY


async def test_repeated_request_for_the_same_trip_state_returns_the_existing_document(
    client: httpx.AsyncClient, trip_with_items: SharedTrip, db_session: AsyncSession
) -> None:
    first = await request_document(client, trip_with_items.id)
    second = await request_document(client, trip_with_items.id, username="organizer")

    assert (first.status_code, second.status_code) == (202, 200)
    assert first.json()["id"] == second.json()["id"]
    assert await db_session.scalar(select(func.count()).select_from(Job)) == 1


async def test_concurrent_requests_create_a_single_document(
    app: FastAPI, client: httpx.AsyncClient, trip_with_items: SharedTrip
) -> None:
    headers = await auth_headers(client, "editor")

    responses = await asyncio.gather(
        *(client.post(documents_path(trip_with_items.id), headers=headers) for _ in range(4))
    )

    assert sorted(response.status_code for response in responses) == [200, 200, 200, 202]
    assert len({response.json()["id"] for response in responses}) == 1
    async with app.state.sessionmaker() as fresh:
        assert await fresh.scalar(select(func.count()).select_from(Document)) == 1


async def test_a_booking_change_without_a_version_bump_produces_a_new_document(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    trip_with_items: SharedTrip,
    clock: FrozenClock,
) -> None:
    first = (await request_document(client, trip_with_items.id)).json()
    await record_trip_event(
        db_session,
        trip_id=uuid.UUID(trip_with_items.id),
        kind=TripEventKind.BOOKING_STATUS_CHANGED,
        actor_id=None,
        payload={
            "booking_id": str(uuid.uuid4()),
            "item_id": None,
            "from": "pending",
            "to": "confirmed",
        },
        clock=clock,
    )
    await db_session.commit()

    second = await request_document(client, trip_with_items.id)

    assert second.status_code == 202
    assert second.json()["id"] != first["id"]
    assert second.json()["trip_version"] == first["trip_version"]
    assert (await get_document(client, trip_with_items.id, first["id"]))["outdated"] is True


async def test_later_edits_never_change_an_existing_document(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_with_items: SharedTrip,
    document_storage: LocalDocumentStorage,
    clock: FrozenClock,
) -> None:
    document_id = (await request_document(client, trip_with_items.id)).json()["id"]
    await run_worker(app, document_storage, clock)
    original = (await download(client, trip_with_items.id, document_id)).content
    items = (
        await client.get(
            f"/trips/{trip_with_items.id}/items", headers=await auth_headers(client, "editor")
        )
    ).json()["items"]
    tour = next(item for item in items if item["offer"]["id"] == "tour")
    removed = await client.delete(
        f"/trips/{trip_with_items.id}/items/{tour['id']}",
        params={"expected_version": 1},
        headers=await auth_headers(client, "editor"),
    )
    assert removed.status_code == 200, removed.text

    body = await get_document(client, trip_with_items.id, document_id)
    assert body["outdated"] is True
    assert body["trip_version"] == 1
    assert (await download(client, trip_with_items.id, document_id)).content == original
    # Regenerating from the snapshot still shows the trip as it was, byte for byte.
    snapshot = load_snapshot((await stored_document(app, document_id)).snapshot)
    assert HtmlRenderer().render(snapshot) == original
    newer = (await request_document(client, trip_with_items.id)).json()
    assert newer["id"] != document_id and newer["trip_version"] == 2


async def test_a_crash_after_the_file_is_written_leaves_the_document_queued_until_rerun(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_with_items: SharedTrip,
    document_storage: LocalDocumentStorage,
    clock: FrozenClock,
) -> None:
    document_id = (await request_document(client, trip_with_items.id)).json()["id"]
    job = await claim_next(app.state.sessionmaker, clock, LEASE)
    assert job is not None
    # The handler stores the file, then the process dies before the job's completion commits.
    async with app.state.sessionmaker() as session:
        await generate_document(
            session, job, renderer=HtmlRenderer(), storage=document_storage, clock=clock
        )
        await session.rollback()
    written = await document_storage.read(f"{document_id}.html")

    stored = await stored_document(app, document_id)
    assert stored.status == DocumentStatus.QUEUED and stored.sha256 is None
    assert (await download(client, trip_with_items.id, document_id)).status_code == 409

    clock.advance(LEASE + timedelta(seconds=1))
    assert await run_worker(app, document_storage, clock)

    body = await get_document(client, trip_with_items.id, document_id)
    assert body["status"] == DocumentStatus.READY
    assert body["sha256"] == hashlib.sha256(written).hexdigest()


async def test_rendering_failures_retry_then_fail_and_a_retry_regenerates_the_document(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_with_items: SharedTrip,
    document_storage: LocalDocumentStorage,
    clock: FrozenClock,
    tmp_path: Path,
) -> None:
    document_id = (await request_document(client, trip_with_items.id)).json()["id"]

    for _ in range(DOCUMENT_MAX_ATTEMPTS):
        assert await run_worker(app, document_storage, clock, BrokenRenderer())
        clock.advance(timedelta(minutes=10))

    body = await get_document(client, trip_with_items.id, document_id)
    assert body["status"] == DocumentStatus.FAILED
    assert body["failure_code"] == DocumentFailure.RENDER_FAILED
    assert "template exploded" in str(body["failure_message"])
    assert not (tmp_path / "documents").exists()

    retried = await client.post(
        documents_path(trip_with_items.id, document_id, "retry"),
        headers=await auth_headers(client, "editor"),
    )
    assert retried.status_code == 202, retried.text
    assert retried.json()["status"] == DocumentStatus.QUEUED
    assert retried.json()["failure_code"] is None
    assert await run_worker(app, document_storage, clock)
    assert (await get_document(client, trip_with_items.id, document_id))["status"] == (
        DocumentStatus.READY
    )


async def test_retry_is_refused_while_a_job_is_live_or_once_ready(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_with_items: SharedTrip,
    document_storage: LocalDocumentStorage,
    clock: FrozenClock,
) -> None:
    document_id = (await request_document(client, trip_with_items.id)).json()["id"]
    retry_path = documents_path(trip_with_items.id, document_id, "retry")
    headers = await auth_headers(client, "editor")

    queued = await client.post(retry_path, headers=headers)
    await run_worker(app, document_storage, clock)
    ready = await client.post(retry_path, headers=headers)

    for response in (queued, ready):
        assert response.status_code == 409
        assert response.json()["code"] == ErrorCode.DOCUMENT_RETRY_NOT_ALLOWED


async def test_retry_recovers_a_document_whose_job_the_queue_gave_up_on(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    trip_with_items: SharedTrip,
    document_storage: LocalDocumentStorage,
    clock: FrozenClock,
) -> None:
    document_id = (await request_document(client, trip_with_items.id)).json()["id"]
    job = await db_session.scalar(select(Job))
    assert job is not None
    job.status = JobStatus.FAILED
    await db_session.commit()

    retried = await client.post(
        documents_path(trip_with_items.id, document_id, "retry"),
        headers=await auth_headers(client, "editor"),
    )

    assert retried.status_code == 202, retried.text
    assert await run_worker(app, document_storage, clock)
    assert (await get_document(client, trip_with_items.id, document_id))["status"] == (
        DocumentStatus.READY
    )


@pytest.mark.parametrize(
    ("damage", "failure"),
    [
        ("delete", DocumentFailure.FILE_MISSING),
        ("corrupt", DocumentFailure.HASH_MISMATCH),
    ],
)
async def test_a_missing_or_altered_file_is_never_served_and_can_be_regenerated(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_with_items: SharedTrip,
    document_storage: LocalDocumentStorage,
    clock: FrozenClock,
    tmp_path: Path,
    damage: str,
    failure: DocumentFailure,
) -> None:
    document_id = (await request_document(client, trip_with_items.id)).json()["id"]
    await run_worker(app, document_storage, clock)
    original = await document_storage.read(f"{document_id}.html")
    path = tmp_path / "documents" / f"{document_id}.html"
    if damage == "delete":
        path.unlink()
    else:
        path.write_bytes(original.replace(b"Lisbon", b"Madrid"))

    response = await download(client, trip_with_items.id, document_id)

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.DOCUMENT_NOT_READY
    body = await get_document(client, trip_with_items.id, document_id)
    assert body["status"] == DocumentStatus.FAILED
    assert body["failure_code"] == failure

    retried = await client.post(
        documents_path(trip_with_items.id, document_id, "retry"),
        headers=await auth_headers(client, "editor"),
    )
    assert retried.status_code == 202
    assert await run_worker(app, document_storage, clock)
    restored = await download(client, trip_with_items.id, document_id)
    assert restored.status_code == 200
    assert restored.content == original


async def test_documents_of_another_trip_are_not_found(
    client: httpx.AsyncClient,
    trip_with_items: SharedTrip,
    document_storage: LocalDocumentStorage,
) -> None:
    document_id = (await request_document(client, trip_with_items.id)).json()["id"]
    headers = await auth_headers(client, "organizer")
    other = await client.post(
        "/trips",
        json={
            "name": "Other",
            "destinations": ["Porto"],
            "starts_on": "2030-07-01",
            "ends_on": "2030-07-02",
            "travelers": 1,
            "budget_amount": "100.00",
        },
        headers=headers,
    )
    other_id = other.json()["id"]

    for path in (
        documents_path(other_id, document_id),
        documents_path(other_id, document_id, "file"),
    ):
        response = await client.get(path, headers=headers)
        assert response.status_code == 404
        assert response.json()["code"] == ErrorCode.DOCUMENT_NOT_FOUND


async def test_list_shows_every_document_newest_first(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    trip_with_items: SharedTrip,
    clock: FrozenClock,
) -> None:
    first = (await request_document(client, trip_with_items.id)).json()["id"]
    clock.advance(timedelta(minutes=1))
    await record_trip_event(
        db_session,
        trip_id=uuid.UUID(trip_with_items.id),
        kind=TripEventKind.BOOKING_STATUS_CHANGED,
        actor_id=None,
        payload={},
        clock=clock,
    )
    await db_session.commit()
    second = (await request_document(client, trip_with_items.id)).json()["id"]

    response = await client.get(
        documents_path(trip_with_items.id), headers=await auth_headers(client, "viewer")
    )

    assert response.status_code == 200
    assert [document["id"] for document in response.json()] == [second, first]
    assert [document["outdated"] for document in response.json()] == [False, True]
