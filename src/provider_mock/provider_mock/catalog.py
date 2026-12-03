"""Fixture catalog and its pure expansion into concrete offers for a search."""

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Self
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from provider_mock.constants import BookingOutcome, OfferScenario, SupplierBehavior
from provider_mock.contract import Category

CENT = Decimal("0.01")
CHECK_IN = time(15, 0)
CHECK_OUT = time(11, 0)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Destination(_Strict):
    name: str
    timezone: str


class Supplier(_Strict):
    id: str
    name: str
    behavior: SupplierBehavior = SupplierBehavior.NORMAL


class Template(_Strict):
    id: str
    supplier: str
    category: Category
    destination: str
    origin: str | None = None
    title: str
    description: str
    restrictions: list[str] = []
    # Local start time for transport and activities; stays use fixed check-in/out times.
    starts_local: time | None = None
    duration_minutes: int | None = Field(default=None, gt=0)
    # Price for the first traveler, plus one amount per additional traveler. For stays
    # both are per night; the offer price is always the total.
    base_price: Decimal = Field(ge=0, decimal_places=2)
    per_extra_traveler: Decimal = Field(default=Decimal("0.00"), ge=0, decimal_places=2)
    max_travelers: int = Field(default=20, ge=1, le=20)
    scenario: OfferScenario = OfferScenario.NONE
    sells_out_after: int = Field(default=2, ge=1)
    booking_outcome: BookingOutcome = BookingOutcome.CONFIRMED
    pending_seconds: int = Field(default=60, ge=0)

    @model_validator(mode="after")
    def check_shape(self) -> Self:
        if self.category == Category.transport and not self.origin:
            raise ValueError(f"transport template {self.id} needs an origin")
        timed = self.category != Category.accommodation
        if timed and (self.starts_local is None or self.duration_minutes is None):
            raise ValueError(f"template {self.id} needs starts_local and duration_minutes")
        return self


class Catalog(_Strict):
    destinations: list[Destination]
    suppliers: list[Supplier]
    templates: list[Template]

    @model_validator(mode="after")
    def check_references(self) -> Self:
        places = {d.name for d in self.destinations}
        suppliers = {s.id for s in self.suppliers}
        for t in self.templates:
            if t.supplier not in suppliers:
                raise ValueError(f"template {t.id} references unknown supplier {t.supplier}")
            for place in (t.destination, t.origin):
                if place is not None and place not in places:
                    raise ValueError(f"template {t.id} references unknown place {place}")
        if len({place_key(d.name) for d in self.destinations}) != len(self.destinations):
            raise ValueError("destination names must differ beyond case and accents")
        if len({t.id for t in self.templates}) != len(self.templates):
            raise ValueError("template ids must be unique")
        return self

    def supplier(self, supplier_id: str) -> Supplier | None:
        return next((s for s in self.suppliers if s.id == supplier_id), None)

    def template(self, template_id: str) -> Template | None:
        return next((t for t in self.templates if t.id == template_id), None)

    def zone(self, place: str) -> ZoneInfo:
        return ZoneInfo(next(d.timezone for d in self.destinations if d.name == place))

    def templates_for(
        self, category: Category, destination: str, origin: str | None
    ) -> list[Template]:
        """Destination and origin match ignoring case and accents; origin only matters
        for transport."""
        return [
            t
            for t in self.templates
            if t.category == category
            and place_key(t.destination) == place_key(destination)
            and (
                category != Category.transport
                or (origin is not None and place_key(t.origin or "") == place_key(origin))
            )
        ]


def place_key(name: str) -> str:
    """Comparison key for location names: the contract requires case-insensitive
    matching; accents are ignored too, so "Valparaiso" finds "Valparaíso"."""
    decomposed = unicodedata.normalize("NFKD", name.strip())
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def load_catalog(path: Path) -> Catalog:
    return Catalog.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class OfferDraft:
    """Terms of a concrete offer before quote validity is applied."""

    id: str
    template: Template
    starts_at: datetime
    starts_zone: str
    ends_at: datetime
    ends_zone: str
    travelers: int
    price: Decimal


def expand(
    catalog: Catalog, template: Template, starts_on: date, ends_on: date, travelers: int
) -> OfferDraft | None:
    """The concrete offer a template yields for a search, or None when it cannot fit
    the party or the inclusive destination-local date window."""
    if travelers > template.max_travelers:
        return None
    destination_zone = catalog.zone(template.destination)
    start_zone = catalog.zone(template.origin) if template.origin else destination_zone
    per_unit = template.base_price + template.per_extra_traveler * (travelers - 1)

    if template.category == Category.accommodation:
        nights = (ends_on - starts_on).days
        if nights < 1:
            return None
        starts_at = datetime.combine(starts_on, CHECK_IN, destination_zone)
        ends_at = datetime.combine(ends_on, CHECK_OUT, destination_zone)
        price = per_unit * nights
    else:
        assert template.starts_local is not None and template.duration_minutes is not None
        starts_at = datetime.combine(starts_on, template.starts_local, start_zone)
        ends_at = (starts_at + timedelta(minutes=template.duration_minutes)).astimezone(
            destination_zone
        )
        price = per_unit

    local_dates = (starts_at.astimezone(destination_zone).date(), ends_at.date())
    if not all(starts_on <= d <= ends_on for d in local_dates):
        return None

    digest = hashlib.sha256(
        f"{template.id}|{starts_on}|{ends_on}|{travelers}".encode()
    ).hexdigest()[:10]
    return OfferDraft(
        id=f"{template.id}-{digest}",
        template=template,
        starts_at=starts_at,
        starts_zone=start_zone.key,
        ends_at=ends_at,
        ends_zone=destination_zone.key,
        travelers=travelers,
        price=price.quantize(CENT, ROUND_HALF_UP),
    )
