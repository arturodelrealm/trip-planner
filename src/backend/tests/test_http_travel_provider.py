"""The HTTP provider maps every provider answer, and every missing answer, to our types and
exceptions. Behavior comes from the real mock; `respx` covers answers the mock never gives."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx
from structlog.testing import capture_logs

from app.core.config import Settings
from app.provider.factory import build_travel_provider
from app.provider.http import HttpTravelProvider
from app.provider.interface import (
    BookingRequest,
    Category,
    ProviderBadRequest,
    ProviderBookingConflict,
    ProviderBookingStatus,
    ProviderError,
    ProviderNotFound,
    ProviderOfferChanged,
    ProviderOfferUnavailable,
    ProviderOutcomeUnknown,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnauthorized,
    ProviderUnavailable,
    SearchQuery,
    TravelProvider,
)
from tests.conftest import (
    PROVIDER_TEST_BASE_URL,
    PROVIDER_TOKEN,
    TEST_DATABASE_URL,
    MockControl,
    make_settings,
)

ACCOMMODATION = SearchQuery(
    category=Category.ACCOMMODATION,
    destination="San Pedro de Atacama",
    starts_on=date(2031, 1, 10),
    ends_on=date(2031, 1, 14),
    travelers=3,
)
# ruta-sur-buses serves this route and answers only after the mock's supplier timeout (1 s).
SLOW_TRANSPORT = SearchQuery(
    category=Category.TRANSPORT,
    destination="Valparaíso",
    origin="Santiago",
    starts_on=date(2031, 1, 10),
    ends_on=date(2031, 1, 14),
    travelers=3,
)
FAKE_BASE_URL = "http://provider.test/v1"


@pytest.fixture
async def provider() -> AsyncIterator[TravelProvider]:
    built, close = build_travel_provider(make_settings(TEST_DATABASE_URL))
    yield built
    await close()


async def test_prices_are_the_provider_amounts_unchanged() -> None:
    """Offer prices are totals; nothing is multiplied by nights or travelers, or rounded."""
    async with httpx.AsyncClient(
        base_url=f"{PROVIDER_TEST_BASE_URL}/v1",
        headers={"Authorization": f"Bearer {PROVIDER_TOKEN}"},
    ) as raw_client:
        raw = await raw_client.post(
            "/offers/search",
            json={
                "category": "accommodation",
                "destination": ACCOMMODATION.destination,
                "startsOn": "2031-01-10",
                "endsOn": "2031-01-14",
                "travelers": 3,
            },
        )
        outcome = await HttpTravelProvider(raw_client).search(ACCOMMODATION)

    raw_prices = {offer["id"]: offer["price"]["amount"] for offer in raw.json()["offers"]}
    assert raw_prices
    assert {offer.id: str(offer.price) for offer in outcome.offers} == raw_prices


async def test_read_timeout_raises_provider_timeout(mock_control: object) -> None:
    provider, close = build_travel_provider(
        make_settings(TEST_DATABASE_URL, provider_read_timeout_seconds=0.2)
    )
    try:
        with pytest.raises(ProviderTimeout):
            await provider.search(SLOW_TRANSPORT)
    finally:
        await close()


async def test_unreachable_provider_raises_unavailable() -> None:
    settings = make_settings(TEST_DATABASE_URL, provider_base_url="http://127.0.0.1:9/v1")
    provider, close = build_travel_provider(settings)
    try:
        with pytest.raises(ProviderUnavailable):
            await provider.search(ACCOMMODATION)
    finally:
        await close()


def test_settings_select_the_http_provider_with_explicit_timeouts() -> None:
    settings = make_settings(
        TEST_DATABASE_URL,
        provider_connect_timeout_seconds=1.5,
        provider_read_timeout_seconds=4,
    )
    provider, _ = build_travel_provider(settings)

    assert isinstance(provider, HttpTravelProvider)
    timeout = provider._client.timeout
    assert (timeout.connect, timeout.read) == (1.5, 4)


def test_an_unknown_provider_setting_is_refused_at_startup() -> None:
    with pytest.raises(ValueError, match="travel_provider"):
        Settings(travel_provider="carrier-pigeon")  # type: ignore[arg-type]


@pytest.fixture
async def fake_http() -> AsyncIterator[tuple[respx.MockRouter, HttpTravelProvider]]:
    with respx.mock(base_url=FAKE_BASE_URL, assert_all_called=False) as router:
        async with httpx.AsyncClient(base_url=FAKE_BASE_URL) as client:
            yield router, HttpTravelProvider(client)


def _error(code: str) -> dict[str, str]:
    return {"code": code, "message": "Provider message.", "requestId": "req-123"}


@pytest.mark.parametrize(
    ("retry_after", "expected"),
    [
        (b"7", 7),
        (None, None),
        (b"soon", None),
        # Header bytes are read as Latin-1, so this arrives as "²": a digit int() cannot parse.
        ("²".encode("latin-1"), None),
        (b"Wed, 21 Oct 2031 07:28:00 GMT", None),
    ],
)
async def test_rate_limit_keeps_retry_after_seconds_only_when_given(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
    retry_after: bytes | None,
    expected: int | None,
) -> None:
    router, provider = fake_http
    headers = {b"Retry-After": retry_after} if retry_after is not None else {}
    router.post("/offers/search").respond(429, json=_error("RATE_LIMITED"), headers=headers)

    with pytest.raises(ProviderRateLimited) as raised:
        await provider.search(ACCOMMODATION)

    assert raised.value.retry_after == expected
    assert raised.value.request_id == "req-123"


async def test_bad_request_is_its_own_error(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
) -> None:
    router, provider = fake_http
    router.post("/offers/search").respond(400, json=_error("BAD_REQUEST"))

    with pytest.raises(ProviderBadRequest) as raised:
        await provider.search(ACCOMMODATION)

    assert raised.value.request_id == "req-123"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(502, text="<html>Bad gateway</html>"),
        httpx.Response(200, json={"offers": "not a list"}),
    ],
    ids=["non-json-502", "unreadable-200"],
)
async def test_unexpected_answers_raise_unavailable_never_an_empty_result(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider], response: httpx.Response
) -> None:
    router, provider = fake_http
    router.post("/offers/search").mock(return_value=response)

    with pytest.raises(ProviderUnavailable):
        await provider.search(ACCOMMODATION)


async def test_undecodable_body_raises_unavailable(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
) -> None:
    router, provider = fake_http
    # A lazy stream, so the body is decoded only when the client reads it.
    router.post("/offers/search").respond(
        200, stream=httpx.ByteStream(b"not gzip"), headers={"Content-Encoding": "gzip"}
    )

    with pytest.raises(ProviderUnavailable):
        await provider.search(ACCOMMODATION)


async def test_request_body_follows_the_contract(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
) -> None:
    router, provider = fake_http
    route = router.post("/offers/search").respond(
        200,
        json={"offers": [], "partial": False, "warnings": [], "searchedAt": "2031-01-01T00:00:00Z"},
    )

    await provider.search(ACCOMMODATION)

    # Optional properties are omitted, never sent as null: the provider rejects null.
    assert json.loads(route.calls.last.request.read()) == {
        "category": "accommodation",
        "destination": "San Pedro de Atacama",
        "startsOn": "2031-01-10",
        "endsOn": "2031-01-14",
        "travelers": 3,
    }


async def test_get_offer_sends_the_id_as_one_encoded_path_segment(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
) -> None:
    router, provider = fake_http
    route = router.get(url__regex=r".*").respond(404, json=_error("NOT_FOUND"))

    with pytest.raises(ProviderNotFound) as raised:
        await provider.get_offer("../bookings/x?y")

    assert route.calls.last.request.url.raw_path == b"/v1/offers/..%2Fbookings%2Fx%3Fy"
    assert raised.value.request_id == "req-123"


async def test_get_offer_maps_an_unavailable_provider(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
) -> None:
    router, provider = fake_http
    router.get("/offers/abc").respond(503, json=_error("SERVICE_UNAVAILABLE"))

    with pytest.raises(ProviderUnavailable):
        await provider.get_offer("abc")


BOOKING_REQUEST = BookingRequest(
    client_reference="ref-1",
    idempotency_key="key-1",
    offer_id="offer-1",
    expected_revision="rev-1",
    # Built without cents, so the test proves the amount is sent with exactly two decimals.
    expected_price=Decimal("420"),
)
BOOKING_BODY: dict[str, Any] = {
    "id": "bk-1",
    "clientReference": "ref-1",
    "status": "confirmed",
    "createdAt": "2031-01-01T10:00:00Z",
    "updatedAt": "2031-01-01T10:00:00Z",
    "offer": {
        "id": "offer-1",
        "providerId": "supplier-1",
        "category": "accommodation",
        "title": "Lodge",
        "description": "A lodge.",
        "destination": "San Pedro de Atacama",
        "startsAt": "2031-01-10T15:00:00-03:00",
        "endsAt": "2031-01-14T11:00:00-03:00",
        "travelers": 3,
        "price": {"amount": "420.00", "currency": "USD"},
        "revision": "rev-1",
        "available": True,
        "validUntil": "2031-01-01T10:15:00Z",
    },
}


@pytest.mark.parametrize("status_code", [200, 201], ids=["replay", "created"])
async def test_create_booking_sends_the_request_and_reads_replays_and_creations_alike(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider], status_code: int
) -> None:
    router, provider = fake_http
    route = router.post("/bookings").respond(status_code, json=BOOKING_BODY)

    booking = await provider.create_booking(BOOKING_REQUEST)

    sent = route.calls.last.request
    assert sent.headers["Idempotency-Key"] == "key-1"
    assert json.loads(sent.read()) == {
        "clientReference": "ref-1",
        "offerId": "offer-1",
        "expectedOfferRevision": "rev-1",
        "expectedPrice": {"amount": "420.00", "currency": "USD"},
    }
    assert booking.id == "bk-1"
    assert booking.status == ProviderBookingStatus.CONFIRMED
    assert booking.offer.price == Decimal("420.00")
    assert booking.failure_code is None


async def test_create_booking_reads_a_failed_booking_with_its_failure(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
) -> None:
    router, provider = fake_http
    body = BOOKING_BODY | {
        "status": "failed",
        "failure": {"code": "SUPPLIER_DECLINED", "message": "Declined."},
    }
    router.post("/bookings").respond(201, json=body)

    booking = await provider.create_booking(BOOKING_REQUEST)

    assert booking.status == ProviderBookingStatus.FAILED
    assert (booking.failure_code, booking.failure_message) == ("SUPPLIER_DECLINED", "Declined.")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(201, json={"id": "bk-1"}),
        httpx.Response(
            201, stream=httpx.ByteStream(b"not gzip"), headers={"Content-Encoding": "gzip"}
        ),
        httpx.Response(500, json=_error("PROVIDER_UNAVAILABLE")),
        httpx.Response(502, text="<html>Bad gateway</html>"),
        httpx.Response(504, text="Gateway timeout"),
        httpx.Response(409, json=_error("SOMETHING_NEW")),
        httpx.Response(409, json=_error("RATE_LIMITED")),
        httpx.Response(409, text="conflict"),
        httpx.Response(302, headers={"Location": "/elsewhere"}),
    ],
    ids=[
        "unreadable-201",
        "undecodable-201",
        "500",
        "502",
        "504",
        "409-unknown-code",
        "409-other-code",
        "409-unreadable",
        "unexpected-status",
    ],
)
async def test_inconclusive_booking_answers_raise_outcome_unknown(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider], response: httpx.Response
) -> None:
    router, provider = fake_http
    router.post("/bookings").mock(return_value=response)

    with pytest.raises(ProviderOutcomeUnknown):
        await provider.create_booking(BOOKING_REQUEST)


@pytest.mark.parametrize(
    "error",
    [httpx.ReadTimeout("timed out"), httpx.ConnectError("refused")],
    ids=["timeout", "connection-error"],
)
async def test_a_missing_booking_answer_raises_outcome_unknown(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider], error: Exception
) -> None:
    router, provider = fake_http
    router.post("/bookings").mock(side_effect=error)

    with pytest.raises(ProviderOutcomeUnknown):
        await provider.create_booking(BOOKING_REQUEST)


@pytest.mark.parametrize(
    ("status_code", "code", "expected"),
    [
        (400, "BAD_REQUEST", ProviderBadRequest),
        (401, "UNAUTHORIZED", ProviderUnauthorized),
        (404, "NOT_FOUND", ProviderNotFound),
        (409, "OFFER_CHANGED", ProviderOfferChanged),
        (409, "OFFER_UNAVAILABLE", ProviderOfferUnavailable),
        (409, "IDEMPOTENCY_CONFLICT", ProviderBookingConflict),
        (409, "REFERENCE_CONFLICT", ProviderBookingConflict),
        (429, "RATE_LIMITED", ProviderRateLimited),
        (503, "PROVIDER_UNAVAILABLE", ProviderUnavailable),
    ],
)
async def test_booking_answers_that_prove_nothing_was_created_map_to_their_own_error(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
    status_code: int,
    code: str,
    expected: type[ProviderError],
) -> None:
    router, provider = fake_http
    router.post("/bookings").respond(status_code, json=_error(code))

    with pytest.raises(ProviderError) as raised:
        await provider.create_booking(BOOKING_REQUEST)

    assert type(raised.value) is expected
    assert raised.value.request_id == "req-123"
    if isinstance(raised.value, ProviderOfferChanged | ProviderBookingConflict):
        assert raised.value.code == code


@pytest.mark.parametrize(("retry_after", "expected"), [(b"7", 7), (None, None)])
async def test_unavailable_booking_keeps_retry_after_only_when_given(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
    retry_after: bytes | None,
    expected: int | None,
) -> None:
    router, provider = fake_http
    headers = {b"Retry-After": retry_after} if retry_after is not None else {}
    router.post("/bookings").respond(503, json=_error("PROVIDER_UNAVAILABLE"), headers=headers)

    with pytest.raises(ProviderUnavailable) as raised:
        await provider.create_booking(BOOKING_REQUEST)

    assert raised.value.retry_after == expected


def _operations(provider: HttpTravelProvider) -> dict[str, Callable[[], Awaitable[object]]]:
    return {
        "search": lambda: provider.search(ACCOMMODATION),
        "get_offer": lambda: provider.get_offer("offer-1"),
        "create_booking": lambda: provider.create_booking(BOOKING_REQUEST),
        "get_booking": lambda: provider.get_booking("bk-1"),
        "get_booking_by_reference": lambda: provider.get_booking_by_reference("ref-1"),
    }


@pytest.mark.parametrize(
    "operation",
    ["search", "get_offer", "create_booking", "get_booking", "get_booking_by_reference"],
)
async def test_unauthorized_raises_its_own_error_on_every_operation(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider], operation: str
) -> None:
    router, provider = fake_http
    router.route(url__regex=r".*").respond(401, json=_error("UNAUTHORIZED"))

    with pytest.raises(ProviderUnauthorized) as raised:
        await _operations(provider)[operation]()

    assert raised.value.request_id == "req-123"


@pytest.mark.parametrize(
    ("operation", "expected_path"),
    [
        ("get_booking", b"/v1/bookings/..%2Fby-reference%2Fx%3Fy"),
        ("get_booking_by_reference", b"/v1/bookings/by-reference/..%2F..%2Foffers%2Fx%3Fy"),
    ],
)
async def test_booking_reads_send_the_id_as_one_encoded_path_segment(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider], operation: str, expected_path: bytes
) -> None:
    router, provider = fake_http
    route = router.get(url__regex=r".*").respond(404, json=_error("NOT_FOUND"))
    identifier = "../by-reference/x?y" if operation == "get_booking" else "../../offers/x?y"

    with pytest.raises(ProviderNotFound):
        await getattr(provider, operation)(identifier)

    assert route.calls.last.request.url.raw_path == expected_path


async def test_booking_calls_are_logged_with_their_identifiers(
    fake_http: tuple[respx.MockRouter, HttpTravelProvider],
) -> None:
    router, provider = fake_http
    router.post("/bookings").respond(409, json=_error("OFFER_CHANGED"))
    router.get("/bookings/bk-1").respond(200, json=BOOKING_BODY)

    with capture_logs() as logs:
        with pytest.raises(ProviderOfferChanged):
            await provider.create_booking(BOOKING_REQUEST)
        await provider.get_booking("bk-1")

    created, read = [entry for entry in logs if entry["event"] == "provider_call"]
    assert (
        created.items()
        >= {
            "operation": "create_booking",
            "client_reference": "ref-1",
            "status_code": 409,
            "provider_request_id": "req-123",
        }.items()
    )
    assert (
        read.items()
        >= {
            "operation": "get_booking",
            "booking_id": "bk-1",
            "status_code": 200,
        }.items()
    )
    assert "duration_ms" in created and "duration_ms" in read


async def test_a_lost_booking_response_is_unknown_and_reconciles_to_one_booking(
    mock_control: MockControl, provider: TravelProvider
) -> None:
    """The mock commits the booking and answers after the client gave up."""
    offer = (await provider.search(ACCOMMODATION)).offers[0]
    request = BookingRequest(
        client_reference="ref-lost",
        idempotency_key="key-lost",
        offer_id=offer.id,
        expected_revision=offer.revision,
        expected_price=offer.price,
    )
    await mock_control.call("POST", "next-booking", {"outcome": "confirmed", "lostResponse": True})
    impatient, close = build_travel_provider(
        make_settings(TEST_DATABASE_URL, provider_read_timeout_seconds=0.5)
    )
    try:
        with pytest.raises(ProviderOutcomeUnknown):
            await impatient.create_booking(request)
    finally:
        await close()

    found = await provider.get_booking_by_reference(request.client_reference)
    replayed = await provider.create_booking(request)

    assert found.status == ProviderBookingStatus.CONFIRMED
    assert replayed.id == found.id
    # A second intent for the same reference is refused, so the provider holds one booking.
    with pytest.raises(ProviderBookingConflict):
        await provider.create_booking(replace(request, idempotency_key="key-second-intent"))
