"""A stored offer snapshot (an item's quote, a booking's accepted offer) is the provider's
`Offer` kept as JSON with the schedule's original offsets, so it reads back exactly as it
was received."""

from typing import Any

from pydantic import TypeAdapter

from app.provider.interface import Offer

_OFFER = TypeAdapter(Offer)


def dump_offer(offer: Offer) -> dict[str, Any]:
    snapshot: dict[str, Any] = _OFFER.dump_python(offer, mode="json")
    return snapshot


def load_offer(snapshot: dict[str, Any]) -> Offer:
    return _OFFER.validate_python(snapshot)
