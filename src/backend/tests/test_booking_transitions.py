import itertools

import pytest

from app.bookings.constants import (
    ACTIVE_STATUSES,
    TERMINAL_STATUSES,
    BookingOutcome,
    BookingStatus,
)
from app.bookings.transitions import next_status

S = BookingStatus
Out = BookingOutcome

# Every (current, outcome) pair, written out so a change to the rules shows up here.
EXPECTED: dict[tuple[BookingStatus, BookingOutcome], BookingStatus] = {
    (S.SUBMITTING, Out.PROVIDER_PENDING): S.PENDING,
    (S.SUBMITTING, Out.PROVIDER_CONFIRMED): S.CONFIRMED,
    (S.SUBMITTING, Out.PROVIDER_FAILED): S.FAILED,
    (S.SUBMITTING, Out.REJECTED): S.REJECTED,
    (S.SUBMITTING, Out.UNCERTAIN): S.UNKNOWN,
    (S.SUBMITTING, Out.RETRY_LATER): S.SUBMITTING,
    (S.UNKNOWN, Out.PROVIDER_PENDING): S.PENDING,
    (S.UNKNOWN, Out.PROVIDER_CONFIRMED): S.CONFIRMED,
    (S.UNKNOWN, Out.PROVIDER_FAILED): S.FAILED,
    (S.UNKNOWN, Out.REJECTED): S.REJECTED,
    (S.UNKNOWN, Out.UNCERTAIN): S.UNKNOWN,
    (S.UNKNOWN, Out.RETRY_LATER): S.UNKNOWN,
    (S.PENDING, Out.PROVIDER_PENDING): S.PENDING,
    (S.PENDING, Out.PROVIDER_CONFIRMED): S.CONFIRMED,
    (S.PENDING, Out.PROVIDER_FAILED): S.FAILED,
    (S.PENDING, Out.REJECTED): S.PENDING,
    (S.PENDING, Out.UNCERTAIN): S.PENDING,
    (S.PENDING, Out.RETRY_LATER): S.PENDING,
    **{(terminal, outcome): terminal for terminal in TERMINAL_STATUSES for outcome in Out},
}

ALL_PAIRS = list(itertools.product(S, Out))


def test_the_table_covers_every_pair() -> None:
    assert set(EXPECTED) == set(ALL_PAIRS)
    assert len(ALL_PAIRS) == 36


def test_status_groups() -> None:
    assert {S.CONFIRMED, S.FAILED, S.REJECTED} == TERMINAL_STATUSES
    assert {S.SUBMITTING, S.UNKNOWN, S.PENDING, S.CONFIRMED} == ACTIVE_STATUSES


@pytest.mark.parametrize(("current", "outcome"), ALL_PAIRS)
def test_next_status_follows_the_table(current: BookingStatus, outcome: BookingOutcome) -> None:
    assert next_status(current, outcome) == EXPECTED[current, outcome]


@pytest.mark.parametrize(("current", "outcome"), ALL_PAIRS)
def test_terminal_states_are_fixed_points(current: BookingStatus, outcome: BookingOutcome) -> None:
    if current in TERMINAL_STATUSES:
        assert next_status(current, outcome) == current


@pytest.mark.parametrize(("current", "outcome"), ALL_PAIRS)
def test_confirmed_and_failed_need_a_provider_body(
    current: BookingStatus, outcome: BookingOutcome
) -> None:
    result = next_status(current, outcome)
    if result != current:
        if result == S.CONFIRMED:
            assert outcome == Out.PROVIDER_CONFIRMED
        if result == S.FAILED:
            assert outcome == Out.PROVIDER_FAILED


@pytest.mark.parametrize("outcome", Out)
def test_pending_never_becomes_unknown_submitting_or_rejected(outcome: BookingOutcome) -> None:
    assert next_status(S.PENDING, outcome) not in {S.UNKNOWN, S.SUBMITTING, S.REJECTED}


@pytest.mark.parametrize(("current", "outcome"), ALL_PAIRS)
def test_only_submitting_stays_submitting(current: BookingStatus, outcome: BookingOutcome) -> None:
    if current != S.SUBMITTING:
        assert next_status(current, outcome) != S.SUBMITTING
