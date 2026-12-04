"""Document renderers: one interface, one implementation per format, chosen from settings.

A renderer turns a `DocumentSnapshot` into bytes and must be deterministic (no clock, no
I/O beyond its own templates), so a rerun after a crash writes the same file and hash.
"""

from collections.abc import Callable
from decimal import Decimal
from typing import Protocol

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from app.bookings.constants import BookingStatus
from app.core.config import DocumentFormat, Settings
from app.documents.schemas import DocumentSnapshot
from app.planning.itinerary import PriceBasis


class DocumentRenderer(Protocol):
    @property
    def format(self) -> str: ...

    @property
    def media_type(self) -> str: ...

    @property
    def extension(self) -> str: ...

    def render(self, snapshot: DocumentSnapshot) -> bytes: ...


class DocumentRenderError(Exception):
    """Any failure inside a renderer, so callers never depend on a template engine's
    exceptions."""


_BASIS_LABELS = {
    PriceBasis.ESTIMATE: "Estimate",
    PriceBasis.EXPIRED_ESTIMATE: "Expired estimate",
    PriceBasis.CONFIRMED: "Confirmed booking price",
    PriceBasis.PENDING: "Booking pending",
    PriceBasis.UNKNOWN: "Booking outcome unknown",
}

_ESTIMATE_BASES = (PriceBasis.ESTIMATE, PriceBasis.EXPIRED_ESTIMATE)

_BOOKING_LABELS = {
    BookingStatus.SUBMITTING: "Being submitted",
    BookingStatus.UNKNOWN: "Outcome unknown",
    BookingStatus.PENDING: "Pending with supplier",
    BookingStatus.CONFIRMED: "Confirmed",
    BookingStatus.FAILED: "Failed",
    BookingStatus.REJECTED: "Rejected",
}


class HtmlRenderer:
    """A self-contained HTML page (inline styles, no external assets) that opens and prints
    in any browser."""

    format = DocumentFormat.HTML.value
    media_type = "text/html; charset=utf-8"
    extension = "html"

    def __init__(self) -> None:
        environment = Environment(
            loader=PackageLoader("app.documents"),
            autoescape=select_autoescape(default=True),
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
        )
        # Decimal formatting is exact; printf-style "%.2f" would go through float.
        environment.filters["money"] = lambda amount: f"{Decimal(amount):.2f}"
        self._template = environment.get_template("trip.html.j2")

    def render(self, snapshot: DocumentSnapshot) -> bytes:
        try:
            return self._template.render(
                s=snapshot,
                basis_labels=_BASIS_LABELS,
                booking_labels=_BOOKING_LABELS,
                estimate_bases=_ESTIMATE_BASES,
            ).encode("utf-8")
        except Exception as exc:
            raise DocumentRenderError(f"{type(exc).__name__}: {exc}") from exc


def build_document_renderer(settings: Settings) -> DocumentRenderer:
    """The one place that maps `DOCUMENT_FORMAT` to a renderer; a new format is a new class
    here and a new `DocumentFormat` value."""
    renderers: dict[DocumentFormat, Callable[[], DocumentRenderer]] = {
        DocumentFormat.HTML: HtmlRenderer,
    }
    return renderers[settings.document_format]()
