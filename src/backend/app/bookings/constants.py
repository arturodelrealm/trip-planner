from enum import StrEnum


class BookingStatus(StrEnum):
    SUBMITTING = "submitting"
    UNKNOWN = "unknown"
    PENDING = "pending"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    REJECTED = "rejected"


TERMINAL_STATUSES = frozenset(
    {BookingStatus.CONFIRMED, BookingStatus.FAILED, BookingStatus.REJECTED}
)
# A booking in one of these statuses may exist at the provider, or does: it blocks a second
# booking of the same item and the item's removal.
ACTIVE_STATUSES = frozenset(
    {
        BookingStatus.SUBMITTING,
        BookingStatus.UNKNOWN,
        BookingStatus.PENDING,
        BookingStatus.CONFIRMED,
    }
)


class BookingOutcome(StrEnum):
    """What one provider interaction proved about a booking."""

    # The provider returned a booking body with this status.
    PROVIDER_PENDING = "provider_pending"
    PROVIDER_CONFIRMED = "provider_confirmed"
    PROVIDER_FAILED = "provider_failed"
    # The provider proved that nothing was created.
    REJECTED = "rejected"
    # The request may have reached the provider; nothing is known.
    UNCERTAIN = "uncertain"
    # The provider asked to retry later (429/503 on submit); nothing was created.
    RETRY_LATER = "retry_later"


class ReviewField(StrEnum):
    """A term of the item's quote that the live offer no longer matches."""

    PRICE = "price"
    REVISION = "revision"
    AVAILABILITY = "availability"
    SCHEDULE = "schedule"


class RejectionCode(StrEnum):
    """`failure_code` of a booking the provider refused to create; no booking exists for it."""

    OFFER_CHANGED = "OFFER_CHANGED"
    OFFER_UNAVAILABLE = "OFFER_UNAVAILABLE"
    BAD_REQUEST = "BAD_REQUEST"
    OFFER_NOT_FOUND = "OFFER_NOT_FOUND"
