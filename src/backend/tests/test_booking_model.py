import itertools
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import ACTIVE_STATUSES, BookingStatus
from app.bookings.models import Booking
from app.itinerary.models import ItineraryItem
from app.provider.interface import Category, SearchQuery
from app.trips import service as trips_service
from app.trips.constants import TripEventKind
from app.trips.models import Trip, TripEvent
from tests.conftest import FrozenClock, SharedTrip, insert_item
from tests.fake_provider import make_offer

ACTIVE = sorted(ACTIVE_STATUSES)
SETTLED_WITHOUT_BOOKING = [BookingStatus.FAILED, BookingStatus.REJECTED]


async def _item(db_session: AsyncSession, trip: SharedTrip, clock: FrozenClock) -> uuid.UUID:
    query = SearchQuery(
        category=Category.ACTIVITY,
        destination="Lisbon",
        starts_on=date(2030, 6, 11),
        ends_on=date(2030, 6, 11),
        travelers=3,
    )
    return uuid.UUID(await insert_item(db_session, trip.id, make_offer(query), clock.now()))


def _booking(
    trip_id: str,
    item_id: uuid.UUID | None,
    status: BookingStatus,
    clock: FrozenClock,
    *,
    intent_id: uuid.UUID | None = None,
) -> Booking:
    unique = uuid.uuid4().hex
    return Booking(
        trip_id=uuid.UUID(trip_id),
        itinerary_item_id=item_id,
        intent_id=intent_id or uuid.uuid4(),
        offer_id="fake-offer-1",
        client_reference=f"ref-{unique}",
        idempotency_key=f"key-{unique}",
        accepted_offer={"id": "fake-offer-1"},
        accepted_price=Decimal("420.00"),
        accepted_revision="rev-1",
        status=status,
        created_at=clock.now(),
        updated_at=clock.now(),
    )


async def _insert(db_session: AsyncSession, *bookings: Booking) -> None:
    db_session.add_all(bookings)
    await db_session.commit()


async def _rejected(db_session: AsyncSession, booking: Booking) -> None:
    db_session.add(booking)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.parametrize(("first", "second"), list(itertools.product(ACTIVE, ACTIVE)))
async def test_the_database_rejects_a_second_active_booking_for_one_item(
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    clock: FrozenClock,
    first: BookingStatus,
    second: BookingStatus,
) -> None:
    item_id = await _item(db_session, shared_trip, clock)
    await _insert(db_session, _booking(shared_trip.id, item_id, first, clock))

    await _rejected(db_session, _booking(shared_trip.id, item_id, second, clock))


@pytest.mark.parametrize("settled", SETTLED_WITHOUT_BOOKING)
@pytest.mark.parametrize("second", [*ACTIVE, *SETTLED_WITHOUT_BOOKING])
async def test_a_failed_or_rejected_booking_does_not_block_a_new_one(
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    clock: FrozenClock,
    settled: BookingStatus,
    second: BookingStatus,
) -> None:
    item_id = await _item(db_session, shared_trip, clock)
    await _insert(
        db_session,
        _booking(shared_trip.id, item_id, settled, clock),
        _booking(shared_trip.id, item_id, second, clock),
    )

    count = await db_session.scalar(
        select(func.count()).where(Booking.itinerary_item_id == item_id)
    )
    assert count == 2


async def test_a_repeated_intent_in_one_trip_is_rejected(
    db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock
) -> None:
    intent_id = uuid.uuid4()
    await _insert(
        db_session,
        _booking(shared_trip.id, None, BookingStatus.REJECTED, clock, intent_id=intent_id),
    )

    await _rejected(
        db_session,
        _booking(shared_trip.id, None, BookingStatus.REJECTED, clock, intent_id=intent_id),
    )


async def test_the_same_intent_in_two_trips_is_accepted(
    db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock
) -> None:
    other_trip = await db_session.get_one(Trip, uuid.UUID(shared_trip.id))
    other_id = uuid.uuid4()
    db_session.add(
        Trip(
            id=other_id,
            name="Other trip",
            starts_on=other_trip.starts_on,
            ends_on=other_trip.ends_on,
            travelers=other_trip.travelers,
            budget_amount=other_trip.budget_amount,
            version=1,
            created_at=clock.now(),
        )
    )
    await db_session.commit()
    intent_id = uuid.uuid4()

    await _insert(
        db_session,
        _booking(shared_trip.id, None, BookingStatus.SUBMITTING, clock, intent_id=intent_id),
        _booking(str(other_id), None, BookingStatus.SUBMITTING, clock, intent_id=intent_id),
    )

    assert len((await db_session.scalars(select(Booking.id))).all()) == 2


@pytest.mark.parametrize("column", ["client_reference", "idempotency_key"])
async def test_client_references_and_idempotency_keys_are_unique(
    db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock, column: str
) -> None:
    first = _booking(shared_trip.id, None, BookingStatus.REJECTED, clock)
    await _insert(db_session, first)
    second = _booking(shared_trip.id, None, BookingStatus.REJECTED, clock)
    setattr(second, column, getattr(first, column))

    await _rejected(db_session, second)


async def test_a_status_outside_the_booking_states_is_rejected(
    db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock
) -> None:
    booking = _booking(shared_trip.id, None, BookingStatus.SUBMITTING, clock)
    await _insert(db_session, booking)

    # Raw SQL, so the check constraint is what refuses it, not the ORM's enum type.
    with pytest.raises(IntegrityError):
        await db_session.execute(
            text("UPDATE bookings SET status = 'cancelled' WHERE id = :id"), {"id": booking.id}
        )
    await db_session.rollback()


async def test_deleting_the_item_keeps_its_bookings_without_the_item(
    db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock
) -> None:
    item_id = await _item(db_session, shared_trip, clock)
    confirmed = _booking(shared_trip.id, item_id, BookingStatus.CONFIRMED, clock)
    failed = _booking(shared_trip.id, item_id, BookingStatus.FAILED, clock)
    await _insert(db_session, confirmed, failed)

    # Bypasses the application, so the foreign key alone decides what happens.
    await db_session.execute(delete(ItineraryItem).where(ItineraryItem.id == item_id))
    await db_session.commit()

    rows = (
        await db_session.execute(
            select(Booking.id, Booking.itinerary_item_id, Booking.status).execution_options(
                populate_existing=True
            )
        )
    ).all()
    assert {(row.id, row.itinerary_item_id, row.status) for row in rows} == {
        (confirmed.id, None, BookingStatus.CONFIRMED),
        (failed.id, None, BookingStatus.FAILED),
    }


async def test_a_trip_event_can_be_recorded_without_an_actor_at_the_current_version(
    db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock
) -> None:
    trip_id = uuid.UUID(shared_trip.id)
    await db_session.execute(text("UPDATE trips SET version = 4 WHERE id = :id"), {"id": trip_id})
    await db_session.commit()

    await trips_service.record_trip_event(
        db_session,
        trip_id=trip_id,
        kind=TripEventKind.BOOKING_STATUS_CHANGED,
        actor_id=None,
        payload={"status": BookingStatus.CONFIRMED},
        clock=clock,
    )
    await db_session.commit()

    version = await db_session.scalar(
        select(Trip.version).where(Trip.id == trip_id).execution_options(populate_existing=True)
    )
    event = (
        await db_session.scalars(
            select(TripEvent).where(TripEvent.trip_id == trip_id).order_by(TripEvent.id.desc())
        )
    ).first()
    assert version == 4
    assert event is not None
    assert (event.kind, event.trip_version, event.actor_id, event.created_at) == (
        TripEventKind.BOOKING_STATUS_CHANGED,
        4,
        None,
        clock.now(),
    )
