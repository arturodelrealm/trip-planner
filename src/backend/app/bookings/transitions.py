"""Booking state transitions: a pure function of the current status and what the provider
proved, so every handler applies the same rules."""

from app.bookings.constants import TERMINAL_STATUSES, BookingOutcome, BookingStatus

_PROVIDER_STATUS = {
    BookingOutcome.PROVIDER_PENDING: BookingStatus.PENDING,
    BookingOutcome.PROVIDER_CONFIRMED: BookingStatus.CONFIRMED,
    BookingOutcome.PROVIDER_FAILED: BookingStatus.FAILED,
}

_SUBMITTING = {
    **_PROVIDER_STATUS,
    BookingOutcome.REJECTED: BookingStatus.REJECTED,
    BookingOutcome.UNCERTAIN: BookingStatus.UNKNOWN,
    BookingOutcome.RETRY_LATER: BookingStatus.SUBMITTING,
}

# Once the request may have reached the provider, it never goes back to `submitting`.
_UNKNOWN = {
    **_PROVIDER_STATUS,
    BookingOutcome.REJECTED: BookingStatus.REJECTED,
    BookingOutcome.UNCERTAIN: BookingStatus.UNKNOWN,
    BookingOutcome.RETRY_LATER: BookingStatus.UNKNOWN,
}

# A pending booking exists at the provider; only a provider body that settles it moves it.
_PENDING = {
    BookingOutcome.PROVIDER_CONFIRMED: BookingStatus.CONFIRMED,
    BookingOutcome.PROVIDER_FAILED: BookingStatus.FAILED,
}

_RULES = {
    BookingStatus.SUBMITTING: _SUBMITTING,
    BookingStatus.UNKNOWN: _UNKNOWN,
    BookingStatus.PENDING: _PENDING,
}


def next_status(current: BookingStatus, outcome: BookingOutcome) -> BookingStatus:
    if current in TERMINAL_STATUSES:
        return current
    return _RULES[current].get(outcome, current)
