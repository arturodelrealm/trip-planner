"""Mock control interface and the state it changes.

These endpoints sit outside the public contract (no `/v1` prefix, no token). They exist
for live sessions and tests; the application never calls them.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from provider_mock.catalog import Catalog
from provider_mock.constants import BookingOutcome, FailureMode, SupplierBehavior
from provider_mock.contract import Code1 as ErrorCode
from provider_mock.db import SessionDep, truncate_all
from provider_mock.errors import ProviderError
from provider_mock.models import CONTROL_STATE_ID, ControlState, OfferRow
from provider_mock.quotes import apply_revision

router = APIRouter(prefix="/_control", tags=["control (not part of the contract)"])


async def load_state(session: AsyncSession, *, for_update: bool = False) -> ControlState:
    state = await session.get(ControlState, CONTROL_STATE_ID, with_for_update=for_update)
    if state is None:
        raise RuntimeError("control state row missing; prepare_database seeds it")
    return state


def mock_now(state: ControlState) -> datetime:
    """Real time shifted by the controllable offset, so expiry can be reproduced
    without waiting."""
    return datetime.now(UTC) + timedelta(seconds=state.clock_offset_seconds)


def supplier_behavior(catalog: Catalog, state: ControlState, supplier_id: str) -> SupplierBehavior:
    override = state.supplier_overrides.get(supplier_id)
    if override is not None:
        return SupplierBehavior(override)
    supplier = catalog.supplier(supplier_id)
    return supplier.behavior if supplier else SupplierBehavior.NORMAL


def raise_global_failure(state: ControlState, retry_after_seconds: int) -> None:
    if state.failure_mode == FailureMode.UNAVAILABLE:
        raise ProviderError(503, ErrorCode.PROVIDER_UNAVAILABLE, "The provider is unavailable.")
    if state.failure_mode == FailureMode.RATE_LIMITED:
        raise ProviderError(
            429,
            ErrorCode.RATE_LIMITED,
            "Too many requests; retry later.",
            headers={"Retry-After": str(retry_after_seconds)},
        )


class StateOut(BaseModel):
    now: datetime
    clockOffsetSeconds: float
    failureMode: FailureMode
    supplierBehaviors: dict[str, SupplierBehavior]
    nextBookingOutcome: BookingOutcome | None
    nextBookingLostResponse: bool
    nextBookingRemaining: int


class ClockIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    advanceMinutes: float = Field(gt=0)


class OfferOverrideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    price: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] | None = None
    available: bool | None = None


class SupplierIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    behavior: SupplierBehavior


class NextBookingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: BookingOutcome | None = None
    lostResponse: bool = False
    count: int = Field(default=1, ge=1, le=100)


class FailureIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: FailureMode


async def _state_out(request: Request, session: AsyncSession) -> StateOut:
    catalog: Catalog = request.app.state.catalog
    state = await load_state(session)
    await session.commit()
    return StateOut(
        now=mock_now(state),
        clockOffsetSeconds=state.clock_offset_seconds,
        failureMode=FailureMode(state.failure_mode),
        supplierBehaviors={
            s.id: supplier_behavior(catalog, state, s.id) for s in catalog.suppliers
        },
        nextBookingOutcome=(
            BookingOutcome(state.next_booking_outcome) if state.next_booking_outcome else None
        ),
        nextBookingLostResponse=state.next_booking_lost_response,
        nextBookingRemaining=state.next_booking_remaining,
    )


@router.get("/state")
async def get_state(request: Request, session: SessionDep) -> StateOut:
    return await _state_out(request, session)


@router.post("/clock")
async def advance_clock(body: ClockIn, request: Request, session: SessionDep) -> StateOut:
    state = await load_state(session, for_update=True)
    state.clock_offset_seconds += body.advanceMinutes * 60
    await session.commit()
    return await _state_out(request, session)


@router.delete("/clock")
async def reset_clock(request: Request, session: SessionDep) -> StateOut:
    state = await load_state(session, for_update=True)
    state.clock_offset_seconds = 0.0
    await session.commit()
    return await _state_out(request, session)


@router.post("/offers/{offer_id}")
async def override_offer(
    offer_id: str, body: OfferOverrideIn, session: SessionDep
) -> dict[str, str]:
    """Changes current terms of an offer a search already returned; the revision follows."""
    offer = await session.get(OfferRow, offer_id, with_for_update=True)
    if offer is None:
        raise ProviderError(404, ErrorCode.NOT_FOUND, "Unknown offer; run a search first.")
    if body.price is not None:
        offer.price = body.price
    if body.available is not None:
        offer.available = body.available
    apply_revision(offer)
    await session.commit()
    return {"id": offer.id, "revision": offer.revision}


@router.post("/suppliers/{supplier_id}")
async def set_supplier_behavior(
    supplier_id: str, body: SupplierIn, request: Request, session: SessionDep
) -> StateOut:
    catalog: Catalog = request.app.state.catalog
    if catalog.supplier(supplier_id) is None:
        raise ProviderError(404, ErrorCode.NOT_FOUND, "Unknown supplier.")
    state = await load_state(session, for_update=True)
    state.supplier_overrides = {**state.supplier_overrides, supplier_id: body.behavior.value}
    await session.commit()
    return await _state_out(request, session)


@router.delete("/suppliers/{supplier_id}")
async def clear_supplier_behavior(
    supplier_id: str, request: Request, session: SessionDep
) -> StateOut:
    state = await load_state(session, for_update=True)
    state.supplier_overrides = {
        k: v for k, v in state.supplier_overrides.items() if k != supplier_id
    }
    await session.commit()
    return await _state_out(request, session)


@router.post("/next-booking")
async def arm_next_booking(body: NextBookingIn, request: Request, session: SessionDep) -> StateOut:
    """Forces the outcome of the next `count` accepted bookings and, with lostResponse,
    commits them but answers too late for the client to receive the response."""
    state = await load_state(session, for_update=True)
    state.next_booking_outcome = body.outcome.value if body.outcome else None
    state.next_booking_lost_response = body.lostResponse
    state.next_booking_remaining = body.count
    await session.commit()
    return await _state_out(request, session)


@router.post("/failure")
async def set_failure_mode(body: FailureIn, request: Request, session: SessionDep) -> StateOut:
    state = await load_state(session, for_update=True)
    state.failure_mode = body.mode
    await session.commit()
    return await _state_out(request, session)


@router.post("/reset")
async def reset(request: Request, session: SessionDep) -> StateOut:
    """Deliberate fixture reset: forgets every offer, booking, key, and control change."""
    await truncate_all(session)
    session.add(ControlState(id=CONTROL_STATE_ID))
    await session.commit()
    return await _state_out(request, session)
