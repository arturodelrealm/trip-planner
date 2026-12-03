"""In-memory `TravelProvider` for tests: answers from configured outcomes or errors."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.money import Currency
from app.provider.interface import (
    Offer,
    ProviderError,
    ProviderNotFound,
    SearchOutcome,
    SearchQuery,
    SupplierWarning,
    SupplierWarningCode,
)

SEARCHED_AT = datetime(2030, 6, 1, 12, 0, tzinfo=UTC)


def make_offer(
    query: SearchQuery, *, offer_id: str = "fake-offer-1", price: str = "420.00"
) -> Offer:
    starts_at = datetime.combine(query.starts_on, datetime.min.time(), tzinfo=UTC)
    return Offer(
        id=offer_id,
        provider_id="fake-supplier",
        category=query.category,
        title="Fake option",
        description="An option made up for tests.",
        destination=query.destination,
        origin=query.origin,
        starts_at=starts_at + timedelta(hours=15),
        ends_at=starts_at + timedelta(days=1, hours=11),
        travelers=query.travelers,
        price=Decimal(price),
        currency=Currency.USD,
        revision="rev-1",
        available=True,
        valid_until=SEARCHED_AT + timedelta(minutes=15),
        restrictions=("Non-refundable simulated booking",),
    )


@dataclass
class FakeTravelProvider:
    """Without configuration a search is complete with one offer. `outcomes` and `errors`
    are keyed by destination; `partial_destinations` answer with one supplier warning.
    `get_offer` answers from `offers`, which every search fills, or raises the error in
    `offer_errors`; tests change an entry of `offers` to model changed terms."""

    outcomes: dict[str, SearchOutcome] = field(default_factory=dict)
    errors: dict[str, ProviderError] = field(default_factory=dict)
    empty_destinations: set[str] = field(default_factory=set)
    partial_destinations: set[str] = field(default_factory=set)
    queries: list[SearchQuery] = field(default_factory=list)
    offers: dict[str, Offer] = field(default_factory=dict)
    offer_errors: dict[str, ProviderError] = field(default_factory=dict)
    offer_requests: list[str] = field(default_factory=list)

    async def get_offer(self, offer_id: str) -> Offer:
        self.offer_requests.append(offer_id)
        if offer_id in self.offer_errors:
            raise self.offer_errors[offer_id]
        if offer_id not in self.offers:
            raise ProviderNotFound("No visible offer exists for this id.", "fake-request")
        return self.offers[offer_id]

    async def search(self, query: SearchQuery) -> SearchOutcome:
        outcome = await self._search(query)
        self.offers.update((offer.id, offer) for offer in outcome.offers)
        return outcome

    async def _search(self, query: SearchQuery) -> SearchOutcome:
        self.queries.append(query)
        if query.destination in self.errors:
            raise self.errors[query.destination]
        if query.destination in self.outcomes:
            return self.outcomes[query.destination]
        if query.destination in self.empty_destinations:
            return SearchOutcome(offers=(), partial=False, warnings=(), searched_at=SEARCHED_AT)
        partial = query.destination in self.partial_destinations
        warnings = (
            (
                SupplierWarning(
                    provider_id="slow-supplier",
                    code=SupplierWarningCode.PROVIDER_TIMEOUT,
                    message="The supplier did not answer in time.",
                ),
            )
            if partial
            else ()
        )
        return SearchOutcome(
            offers=(make_offer(query),), partial=partial, warnings=warnings, searched_at=SEARCHED_AT
        )
