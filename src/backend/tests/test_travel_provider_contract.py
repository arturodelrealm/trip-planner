"""One contract suite for every `TravelProvider` implementation: the test fake and the
HTTP client against the real provider mock. Search and booking code rely only on what this
proves."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any

import pytest

from app.provider.contract import Code1 as ProviderErrorCode
from app.provider.factory import build_travel_provider
from app.provider.interface import (
    BookingRequest,
    Category,
    Offer,
    ProviderBookingConflict,
    ProviderBookingStatus,
    ProviderNotFound,
    ProviderOfferChanged,
    ProviderOfferUnavailable,
    ProviderRateLimited,
    ProviderUnavailable,
    SearchQuery,
    SupplierWarningCode,
    TravelProvider,
)
from tests.conftest import TEST_DATABASE_URL, MockControl, make_settings
from tests.fake_provider import FAKE_REQUEST_ID, BookingOperation, FakeTravelProvider


class Scenario(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    EMPTY = "empty"
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"


def _query(category: Category, destination: str, origin: str | None = None) -> SearchQuery:
    return SearchQuery(
        category=category,
        destination=destination,
        starts_on=date(2031, 1, 10),
        ends_on=date(2031, 1, 14),
        travelers=3,
        origin=origin,
    )


# Queries the mock answers with each scenario (see the README's reproducible behaviors).
QUERIES = {
    Scenario.COMPLETE: _query(Category.ACCOMMODATION, "San Pedro de Atacama"),
    Scenario.PARTIAL: _query(Category.TRANSPORT, "Valparaíso", origin="Santiago"),
    Scenario.EMPTY: _query(Category.ACTIVITY, "Santiago"),
    Scenario.UNAVAILABLE: _query(Category.ACCOMMODATION, "San Pedro de Atacama"),
    # altiplano-lodges is the only accommodation supplier in San Pedro de Atacama.
    Scenario.RATE_LIMITED: _query(Category.ACCOMMODATION, "San Pedro de Atacama"),
}


class BookingScenario(StrEnum):
    CONFIRMED = "confirmed"
    PENDING = "pending"
    FAILED = "failed"
    OFFER_UNAVAILABLE = "offer_unavailable"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"


# The mock's next accepted booking takes the armed outcome.
MOCK_OUTCOMES = {
    BookingScenario.CONFIRMED: "confirmed",
    BookingScenario.PENDING: "pending_then_confirmed",
    BookingScenario.FAILED: "failed",
}
FAKE_OUTCOMES = {
    BookingScenario.CONFIRMED: ProviderBookingStatus.CONFIRMED,
    BookingScenario.PENDING: ProviderBookingStatus.PENDING,
    BookingScenario.FAILED: ProviderBookingStatus.FAILED,
}
MOCK_FAILURES = {
    BookingScenario.RATE_LIMITED: "rate_limited",
    BookingScenario.UNAVAILABLE: "unavailable",
}


@dataclass
class Harness:
    provider: TravelProvider
    arrange: Callable[[Scenario], Awaitable[SearchQuery]]
    # Prepares the next create_booking for the searched offer.
    arrange_booking: Callable[[BookingScenario, Offer], Awaitable[None]]
    # Changes the offer's current price, as a later quote would; the revision follows.
    change_price: Callable[[Offer, Decimal], Awaitable[None]]


def _fake_harness() -> Harness:
    fake = FakeTravelProvider(
        empty_destinations={QUERIES[Scenario.EMPTY].destination},
        partial_destinations={QUERIES[Scenario.PARTIAL].destination},
    )

    async def arrange(scenario: Scenario) -> SearchQuery:
        query = QUERIES[scenario]
        if scenario == Scenario.UNAVAILABLE:
            fake.errors[query.destination] = ProviderUnavailable("Down.", "fake-request")
        if scenario == Scenario.RATE_LIMITED:
            fake.errors[query.destination] = ProviderRateLimited("Slow down.", "fake-request", 5)
        return query

    async def arrange_booking(scenario: BookingScenario, offer: Offer) -> None:
        match scenario:
            case BookingScenario.CONFIRMED | BookingScenario.PENDING | BookingScenario.FAILED:
                fake.booking_outcome = FAKE_OUTCOMES[scenario]
            case BookingScenario.OFFER_UNAVAILABLE:
                fake.offers[offer.id] = replace(offer, available=False)
            case BookingScenario.RATE_LIMITED:
                fake.booking_errors[BookingOperation.CREATE] = [
                    ProviderRateLimited("Slow down.", FAKE_REQUEST_ID, 5)
                ]
            case BookingScenario.UNAVAILABLE:
                fake.booking_errors[BookingOperation.CREATE] = [
                    ProviderUnavailable("Down.", FAKE_REQUEST_ID)
                ]

    async def change_price(offer: Offer, price: Decimal) -> None:
        fake.offers[offer.id] = replace(offer, price=price, revision=f"{offer.revision}-changed")

    return Harness(fake, arrange, arrange_booking, change_price)


@pytest.fixture(params=["fake", "http"])
async def harness(
    request: pytest.FixtureRequest, mock_control: MockControl
) -> AsyncIterator[Harness]:
    if request.param == "fake":
        yield _fake_harness()
        return
    control = mock_control
    provider, close = build_travel_provider(make_settings(TEST_DATABASE_URL))

    async def arrange(scenario: Scenario) -> SearchQuery:
        if scenario == Scenario.UNAVAILABLE:
            await control.call("POST", "failure", {"mode": "unavailable"})
        if scenario == Scenario.RATE_LIMITED:
            await control.call("POST", "suppliers/altiplano-lodges", {"behavior": "rate_limited"})
        return QUERIES[scenario]

    async def arrange_booking(scenario: BookingScenario, offer: Offer) -> None:
        if scenario in MOCK_OUTCOMES:
            await control.call("POST", "next-booking", {"outcome": MOCK_OUTCOMES[scenario]})
        if scenario == BookingScenario.OFFER_UNAVAILABLE:
            await control.call("POST", f"offers/{offer.id}", {"available": False})
        if scenario in MOCK_FAILURES:
            await control.call("POST", "failure", {"mode": MOCK_FAILURES[scenario]})

    async def change_price(offer: Offer, price: Decimal) -> None:
        await control.call("POST", f"offers/{offer.id}", {"price": str(price)})

    yield Harness(provider, arrange, arrange_booking, change_price)
    await close()


async def test_complete_search_returns_offers_that_fit_the_query(harness: Harness) -> None:
    query = await harness.arrange(Scenario.COMPLETE)

    outcome = await harness.provider.search(query)

    assert outcome.offers
    assert outcome.partial is False
    assert outcome.warnings == ()
    assert outcome.searched_at.tzinfo is not None
    for offer in outcome.offers:
        assert offer.category == query.category
        assert offer.travelers == query.travelers
        assert isinstance(offer.price, Decimal)
        assert offer.price == offer.price.quantize(Decimal("0.01"))
        assert offer.starts_at.tzinfo is not None
        assert offer.ends_at > offer.starts_at
        assert offer.valid_until.tzinfo is not None
        assert offer.revision


async def test_partial_search_keeps_offers_and_reports_each_failed_supplier(
    harness: Harness,
) -> None:
    outcome = await harness.provider.search(await harness.arrange(Scenario.PARTIAL))

    assert outcome.partial is True
    assert outcome.offers
    assert outcome.warnings
    for warning in outcome.warnings:
        assert isinstance(warning.code, SupplierWarningCode)
        assert warning.provider_id


async def test_search_without_matches_is_empty_not_an_error(harness: Harness) -> None:
    outcome = await harness.provider.search(await harness.arrange(Scenario.EMPTY))

    assert outcome.offers == ()
    assert outcome.partial is False


async def test_unavailable_provider_raises_instead_of_returning_no_offers(
    harness: Harness,
) -> None:
    query = await harness.arrange(Scenario.UNAVAILABLE)

    with pytest.raises(ProviderUnavailable) as raised:
        await harness.provider.search(query)

    assert raised.value.request_id


async def test_rate_limited_search_raises_with_retry_after(harness: Harness) -> None:
    query = await harness.arrange(Scenario.RATE_LIMITED)

    with pytest.raises(ProviderRateLimited) as raised:
        await harness.provider.search(query)

    assert raised.value.retry_after is not None and raised.value.retry_after > 0
    assert raised.value.request_id


async def test_get_offer_returns_the_current_terms_of_a_searched_offer(harness: Harness) -> None:
    query = await harness.arrange(Scenario.COMPLETE)
    searched = (await harness.provider.search(query)).offers[0]

    offer = await harness.provider.get_offer(searched.id)

    assert offer.id == searched.id
    assert offer.category == searched.category
    assert offer.travelers == query.travelers
    assert isinstance(offer.price, Decimal)
    assert offer.starts_at.tzinfo is not None
    assert offer.valid_until.tzinfo is not None
    assert offer.revision


async def test_get_offer_for_an_unknown_id_raises_not_found(harness: Harness) -> None:
    with pytest.raises(ProviderNotFound):
        await harness.provider.get_offer("no-such-offer")


async def _searched_offer(harness: Harness) -> Offer:
    return (await harness.provider.search(await harness.arrange(Scenario.COMPLETE))).offers[0]


def _booking_request(offer: Offer, **changes: Any) -> BookingRequest:
    request = BookingRequest(
        client_reference=f"ref-{uuid.uuid4().hex}",
        idempotency_key=f"key-{uuid.uuid4().hex}",
        offer_id=offer.id,
        expected_revision=offer.revision,
        expected_price=offer.price,
    )
    return replace(request, **changes)


@pytest.mark.parametrize(
    ("scenario", "status"),
    [
        (BookingScenario.CONFIRMED, ProviderBookingStatus.CONFIRMED),
        (BookingScenario.PENDING, ProviderBookingStatus.PENDING),
        (BookingScenario.FAILED, ProviderBookingStatus.FAILED),
    ],
)
async def test_create_booking_returns_the_provider_outcome_and_accepted_snapshot(
    harness: Harness, scenario: BookingScenario, status: ProviderBookingStatus
) -> None:
    offer = await _searched_offer(harness)
    await harness.arrange_booking(scenario, offer)
    request = _booking_request(offer)

    booking = await harness.provider.create_booking(request)

    assert booking.id
    assert booking.status == status
    assert booking.client_reference == request.client_reference
    assert booking.offer.id == offer.id
    assert booking.offer.revision == offer.revision
    assert isinstance(booking.offer.price, Decimal)
    assert booking.offer.price == offer.price
    assert booking.created_at.tzinfo is not None
    assert booking.updated_at >= booking.created_at
    if status == ProviderBookingStatus.FAILED:
        assert booking.failure_code and booking.failure_message
    else:
        assert booking.failure_code is None and booking.failure_message is None


async def test_replaying_the_same_request_returns_the_same_booking(harness: Harness) -> None:
    offer = await _searched_offer(harness)
    request = _booking_request(offer)
    first = await harness.provider.create_booking(request)

    replayed = await harness.provider.create_booking(request)

    assert replayed.id == first.id
    assert replayed.status == first.status
    assert replayed.offer.price == first.offer.price


async def test_replay_after_the_quote_changed_returns_the_original_booking(
    harness: Harness,
) -> None:
    offer = await _searched_offer(harness)
    request = _booking_request(offer)
    first = await harness.provider.create_booking(request)
    await harness.change_price(offer, offer.price + Decimal("10.00"))

    replayed = await harness.provider.create_booking(request)

    assert replayed.id == first.id
    assert replayed.offer.price == offer.price
    assert replayed.offer.revision == offer.revision


async def test_same_key_with_a_different_request_is_an_idempotency_conflict(
    harness: Harness,
) -> None:
    offer = await _searched_offer(harness)
    request = _booking_request(offer)
    await harness.provider.create_booking(request)

    with pytest.raises(ProviderBookingConflict) as raised:
        await harness.provider.create_booking(
            replace(request, client_reference=f"ref-{uuid.uuid4().hex}")
        )

    assert raised.value.code == ProviderErrorCode.IDEMPOTENCY_CONFLICT
    assert raised.value.request_id


async def test_a_new_key_for_a_used_reference_is_a_reference_conflict(harness: Harness) -> None:
    offer = await _searched_offer(harness)
    request = _booking_request(offer)
    await harness.provider.create_booking(request)

    with pytest.raises(ProviderBookingConflict) as raised:
        await harness.provider.create_booking(
            replace(request, idempotency_key=f"key-{uuid.uuid4().hex}")
        )

    assert raised.value.code == ProviderErrorCode.REFERENCE_CONFLICT


@pytest.mark.parametrize(
    "changes",
    [{"expected_price": Decimal("1.00")}, {"expected_revision": "stale-revision"}],
    ids=["price", "revision"],
)
async def test_booking_at_terms_that_no_longer_hold_raises_offer_changed(
    harness: Harness, changes: dict[str, Any]
) -> None:
    offer = await _searched_offer(harness)
    request = _booking_request(offer, **changes)

    with pytest.raises(ProviderOfferChanged) as raised:
        await harness.provider.create_booking(request)

    assert raised.value.code == ProviderErrorCode.OFFER_CHANGED
    with pytest.raises(ProviderNotFound):
        await harness.provider.get_booking_by_reference(request.client_reference)


async def test_booking_an_unavailable_offer_raises_offer_unavailable(harness: Harness) -> None:
    offer = await _searched_offer(harness)
    await harness.arrange_booking(BookingScenario.OFFER_UNAVAILABLE, offer)

    with pytest.raises(ProviderOfferUnavailable) as raised:
        await harness.provider.create_booking(_booking_request(offer))

    assert raised.value.code == ProviderErrorCode.OFFER_UNAVAILABLE


async def test_rate_limited_booking_raises_with_integer_retry_after(harness: Harness) -> None:
    offer = await _searched_offer(harness)
    await harness.arrange_booking(BookingScenario.RATE_LIMITED, offer)

    with pytest.raises(ProviderRateLimited) as raised:
        await harness.provider.create_booking(_booking_request(offer))

    assert isinstance(raised.value.retry_after, int) and raised.value.retry_after > 0
    assert raised.value.request_id


async def test_unavailable_provider_booking_raises_unavailable(harness: Harness) -> None:
    offer = await _searched_offer(harness)
    await harness.arrange_booking(BookingScenario.UNAVAILABLE, offer)

    with pytest.raises(ProviderUnavailable) as raised:
        await harness.provider.create_booking(_booking_request(offer))

    assert raised.value.request_id


async def test_get_booking_and_by_reference_return_the_created_booking(harness: Harness) -> None:
    offer = await _searched_offer(harness)
    request = _booking_request(offer)
    created = await harness.provider.create_booking(request)

    by_id = await harness.provider.get_booking(created.id)
    by_reference = await harness.provider.get_booking_by_reference(request.client_reference)

    assert by_id == created
    assert by_reference == created


async def test_unknown_booking_id_or_reference_raises_not_found(harness: Harness) -> None:
    with pytest.raises(ProviderNotFound):
        await harness.provider.get_booking("no-such-booking")
    with pytest.raises(ProviderNotFound):
        await harness.provider.get_booking_by_reference("no-such-reference")
