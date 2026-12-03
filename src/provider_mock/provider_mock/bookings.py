import asyncio
import hashlib
import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from provider_mock.auth import Caller
from provider_mock.catalog import Catalog
from provider_mock.constants import SUPPLIER_FAILURE_CODE, BookingOutcome, SupplierBehavior
from provider_mock.contract import Booking, BookingFailure, CreateBookingRequest, Offer, Status
from provider_mock.contract import Code1 as ErrorCode
from provider_mock.control import load_state, mock_now, raise_global_failure, supplier_behavior
from provider_mock.db import SessionDep
from provider_mock.errors import ProviderError
from provider_mock.models import BookingRow, OfferRow
from provider_mock.quotes import to_contract
from provider_mock.settings import Settings

router = APIRouter(prefix="/v1", tags=["bookings"])

SUPPLIER_FAILURE_MESSAGE = "The supplier could not confirm this booking."


def request_hash(body: CreateBookingRequest) -> str:
    """Semantic body identity: property order and equivalent amount spellings do not
    make a request different."""
    payload = body.model_dump(mode="json")
    payload["expectedPrice"]["amount"] = str(Decimal(body.expectedPrice.amount))
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


async def advisory_lock(session: AsyncSession, name: str) -> None:
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(name, 0))))


def resolve_pending(booking: BookingRow, now: datetime) -> None:
    """Pending bookings resolve lazily when read after their delay; the outcome is
    persisted by the caller's commit and never changes again."""
    if booking.status != Status.pending or booking.resolves_at is None:
        return
    if booking.resolves_at > now or booking.final_status is None:
        return
    booking.status = booking.final_status
    booking.updated_at = max(booking.resolves_at, booking.created_at)
    if booking.status == Status.failed:
        booking.failure_code = SUPPLIER_FAILURE_CODE
        booking.failure_message = SUPPLIER_FAILURE_MESSAGE


def booking_body(booking: BookingRow) -> dict[str, object]:
    failure = (
        BookingFailure(code=booking.failure_code, message=booking.failure_message)
        if booking.failure_code and booking.failure_message
        else None
    )
    contract = Booking(
        id=booking.id,
        clientReference=booking.client_reference,
        offer=Offer.model_validate(booking.offer),
        status=Status(booking.status),
        createdAt=booking.created_at,
        updatedAt=booking.updated_at,
        failure=failure,
    )
    return contract.model_dump(mode="json", exclude_none=True)


def _outcome(catalog: Catalog, offer: OfferRow, armed: str | None) -> tuple[BookingOutcome, int]:
    template = catalog.template(offer.template_id)
    outcome = (
        BookingOutcome(armed)
        if armed
        else (template.booking_outcome if template else BookingOutcome.CONFIRMED)
    )
    return outcome, template.pending_seconds if template else 60


@router.post("/bookings", status_code=201)
async def create_booking(
    body: CreateBookingRequest,
    caller: Caller,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    settings: Settings = request.app.state.settings
    catalog: Catalog = request.app.state.catalog
    state = await load_state(session)
    raise_global_failure(state, settings.retry_after_seconds)
    digest = request_hash(body)

    # 1. Resolve the key first, so a retry returns the original booking even after the
    #    quote has changed. The lock serializes concurrent requests with the same key.
    await advisory_lock(session, f"key:{caller}:{idempotency_key}")
    existing = await session.scalar(
        select(BookingRow).where(
            BookingRow.caller == caller, BookingRow.idempotency_key == idempotency_key
        )
    )
    if existing is not None:
        if existing.request_hash != digest:
            raise ProviderError(
                409,
                ErrorCode.IDEMPOTENCY_CONFLICT,
                "This Idempotency-Key was used with a different request body.",
            )
        resolve_pending(existing, mock_now(state))
        result = booking_body(existing)
        await session.commit()
        return JSONResponse(result, status_code=200)

    # 2. A reference belongs to one accepted intent for the dataset's lifetime.
    await advisory_lock(session, f"ref:{caller}:{body.clientReference}")
    if await session.scalar(
        select(BookingRow.id).where(
            BookingRow.caller == caller, BookingRow.client_reference == body.clientReference
        )
    ):
        raise ProviderError(
            409,
            ErrorCode.REFERENCE_CONFLICT,
            "This clientReference already belongs to an accepted booking.",
        )

    # 3. Current terms, checked atomically under the offer's row lock.
    offer = await session.get(OfferRow, body.offerId, with_for_update=True)
    if offer is None:
        raise ProviderError(404, ErrorCode.NOT_FOUND, "No visible offer exists for this id.")
    behavior = supplier_behavior(catalog, state, offer.provider_id)
    if behavior in (SupplierBehavior.UNAVAILABLE, SupplierBehavior.TIMEOUT):
        raise ProviderError(503, ErrorCode.PROVIDER_UNAVAILABLE, "The supplier is unavailable.")
    if behavior == SupplierBehavior.RATE_LIMITED:
        raise ProviderError(
            429,
            ErrorCode.RATE_LIMITED,
            "The supplier is rate limiting requests.",
            headers={"Retry-After": str(settings.retry_after_seconds)},
        )
    now = mock_now(state)
    if not offer.available:
        raise ProviderError(409, ErrorCode.OFFER_UNAVAILABLE, "The offer is no longer available.")
    if (
        offer.valid_until <= now
        or offer.revision != body.expectedOfferRevision
        or offer.price != Decimal(body.expectedPrice.amount)
    ):
        raise ProviderError(
            409,
            ErrorCode.OFFER_CHANGED,
            "Price, quote revision, or quote validity changed; review the latest offer.",
        )

    # 4. Accept. An armed control outcome takes precedence over the fixture's.
    lost_response = False
    armed: str | None = None
    if state.next_booking_remaining > 0:
        await session.refresh(state, with_for_update=True)
        if state.next_booking_remaining > 0:
            armed = state.next_booking_outcome
            lost_response = state.next_booking_lost_response
            state.next_booking_remaining -= 1
    outcome, pending_seconds = _outcome(catalog, offer, armed)

    booking = BookingRow(
        id=f"bk-{uuid4().hex[:20]}",
        caller=caller,
        idempotency_key=idempotency_key,
        client_reference=body.clientReference,
        request_hash=digest,
        offer=to_contract(offer).model_dump(mode="json", exclude_none=True),
        created_at=now,
        updated_at=now,
    )
    if outcome == BookingOutcome.CONFIRMED:
        booking.status = Status.confirmed
    elif outcome == BookingOutcome.FAILED:
        booking.status = Status.failed
        booking.failure_code = SUPPLIER_FAILURE_CODE
        booking.failure_message = SUPPLIER_FAILURE_MESSAGE
    else:
        booking.status = Status.pending
        booking.final_status = (
            Status.confirmed if outcome == BookingOutcome.PENDING_THEN_CONFIRMED else Status.failed
        )
        booking.resolves_at = now + timedelta(seconds=pending_seconds * settings.pending_scale)
    session.add(booking)
    await session.flush()
    result = booking_body(booking)
    await session.commit()

    if lost_response:
        # The booking is committed; answering after the client's timeout simulates a
        # response lost in transit.
        await asyncio.sleep(settings.lost_response_delay_seconds)
    return JSONResponse(result, status_code=201)


async def _read_booking(session: AsyncSession, caller: str, *conditions: object) -> JSONResponse:
    booking = await session.scalar(
        select(BookingRow).where(BookingRow.caller == caller, *conditions)  # type: ignore[arg-type]
    )
    if booking is None:
        raise ProviderError(
            404, ErrorCode.NOT_FOUND, "No visible record exists for the supplied identifier."
        )
    resolve_pending(booking, mock_now(await load_state(session)))
    result = booking_body(booking)
    await session.commit()
    return JSONResponse(result)


@router.get("/bookings/by-reference/{clientReference}")
async def get_booking_by_reference(
    clientReference: str,
    caller: Caller,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    settings: Settings = request.app.state.settings
    raise_global_failure(await load_state(session), settings.retry_after_seconds)
    return await _read_booking(session, caller, BookingRow.client_reference == clientReference)


@router.get("/bookings/{bookingId}")
async def get_booking(
    bookingId: str,
    caller: Caller,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    settings: Settings = request.app.state.settings
    raise_global_failure(await load_state(session), settings.retry_after_seconds)
    return await _read_booking(session, caller, BookingRow.id == bookingId)
