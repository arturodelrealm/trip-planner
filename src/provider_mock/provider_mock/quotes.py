"""Quote terms of stored offers: revision, validity, scenarios, and contract shape."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from provider_mock.catalog import CENT, OfferDraft
from provider_mock.constants import OfferScenario
from provider_mock.contract import Category, Currency, Money, Offer
from provider_mock.models import OfferRow

FLAKY_PRICE_FACTOR = Decimal("1.08")


def money(amount: Decimal) -> Money:
    return Money(amount=str(amount.quantize(CENT)), currency=Currency.USD)


def apply_revision(offer: OfferRow) -> None:
    """The revision changes exactly when price, availability, schedule, party size, or
    the validity deadline changes. Instants are normalized to UTC so a row read back
    from the database hashes the same as when it was created."""
    terms = {
        "price": str(offer.price.quantize(CENT)),
        "available": offer.available,
        "startsAt": offer.starts_at.astimezone(UTC).isoformat(),
        "endsAt": offer.ends_at.astimezone(UTC).isoformat(),
        "travelers": offer.travelers,
        "validUntil": offer.valid_until.astimezone(UTC).isoformat(),
    }
    canonical = json.dumps(terms, sort_keys=True, separators=(",", ":"))
    offer.revision = hashlib.sha256(canonical.encode()).hexdigest()[:16]


def new_offer(draft: OfferDraft, now: datetime, ttl: timedelta) -> OfferRow:
    template = draft.template
    offer = OfferRow(
        id=draft.id,
        template_id=template.id,
        provider_id=template.supplier,
        category=template.category.value,
        title=template.title,
        description=template.description,
        destination=template.destination,
        origin=template.origin,
        starts_at=draft.starts_at,
        starts_zone=draft.starts_zone,
        ends_at=draft.ends_at,
        ends_zone=draft.ends_zone,
        travelers=draft.travelers,
        price=draft.price,
        available=True,
        valid_until=now + ttl,
        restrictions=list(template.restrictions),
        scenario=template.scenario.value,
        sells_out_after=template.sells_out_after,
        quote_fetches=0,
    )
    apply_revision(offer)
    return offer


def refresh_if_expired(offer: OfferRow, now: datetime, ttl: timedelta) -> None:
    """An expired quote that can still be quoted gets a new deadline and revision."""
    if offer.available and offer.valid_until <= now:
        offer.valid_until = now + ttl
        apply_revision(offer)


def record_quote_fetch(offer: OfferRow) -> None:
    """Applies the offer's scenario on an explicit quote retrieval."""
    offer.quote_fetches += 1
    if offer.scenario == OfferScenario.FLAKY_PRICE and offer.quote_fetches == 2:
        offer.price = (offer.price * FLAKY_PRICE_FACTOR).quantize(CENT, ROUND_HALF_UP)
    if offer.scenario == OfferScenario.SELLS_OUT and offer.quote_fetches >= offer.sells_out_after:
        offer.available = False
    apply_revision(offer)


def to_contract(offer: OfferRow) -> Offer:
    return Offer(
        id=offer.id,
        providerId=offer.provider_id,
        category=Category(offer.category),
        title=offer.title,
        description=offer.description,
        destination=offer.destination,
        origin=offer.origin,
        startsAt=offer.starts_at.astimezone(ZoneInfo(offer.starts_zone)),
        endsAt=offer.ends_at.astimezone(ZoneInfo(offer.ends_zone)),
        travelers=offer.travelers,
        price=money(offer.price),
        revision=offer.revision,
        available=offer.available,
        validUntil=offer.valid_until,
        restrictions=offer.restrictions or None,
    )
