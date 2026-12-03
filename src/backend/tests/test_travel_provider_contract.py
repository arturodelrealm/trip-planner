"""One contract suite for every `TravelProvider` implementation: the test fake and the
HTTP client against the real provider mock. Search code relies only on what this proves."""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

import pytest

from app.provider.factory import build_travel_provider
from app.provider.interface import (
    Category,
    ProviderNotFound,
    ProviderRateLimited,
    ProviderUnavailable,
    SearchQuery,
    SupplierWarningCode,
    TravelProvider,
)
from tests.conftest import TEST_DATABASE_URL, MockControl, make_settings
from tests.fake_provider import FakeTravelProvider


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


@dataclass
class Harness:
    provider: TravelProvider
    arrange: Callable[[Scenario], Awaitable[SearchQuery]]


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

    return Harness(fake, arrange)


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

    yield Harness(provider, arrange)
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
