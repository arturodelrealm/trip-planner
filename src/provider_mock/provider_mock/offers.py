import asyncio
from datetime import datetime, timedelta

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from provider_mock.auth import Caller
from provider_mock.catalog import Catalog, OfferDraft, expand
from provider_mock.constants import SupplierBehavior
from provider_mock.contract import Category, Offer, SearchRequest, SearchResponse, SupplierWarning
from provider_mock.contract import Code as WarningCode
from provider_mock.contract import Code1 as ErrorCode
from provider_mock.control import load_state, mock_now, raise_global_failure, supplier_behavior
from provider_mock.db import SessionDep
from provider_mock.errors import ProviderError
from provider_mock.models import OfferRow
from provider_mock.quotes import new_offer, record_quote_fetch, refresh_if_expired, to_contract
from provider_mock.settings import Settings

router = APIRouter(prefix="/v1", tags=["offers"])

FAILURE_WARNINGS = {
    SupplierBehavior.TIMEOUT: (
        WarningCode.PROVIDER_TIMEOUT,
        "The supplier did not respond in time.",
    ),
    SupplierBehavior.UNAVAILABLE: (
        WarningCode.PROVIDER_UNAVAILABLE,
        "The supplier is unavailable.",
    ),
    SupplierBehavior.RATE_LIMITED: (
        WarningCode.RATE_LIMITED,
        "The supplier is rate limiting requests.",
    ),
}


def _validate(body: SearchRequest, catalog: Catalog) -> None:
    # Optional properties may be omitted but are never null in the contract.
    if any(getattr(body, name) is None for name in body.model_fields_set):
        raise ProviderError(400, ErrorCode.BAD_REQUEST, "Optional properties must not be null.")
    if body.endsOn < body.startsOn:
        raise ProviderError(400, ErrorCode.BAD_REQUEST, "endsOn must not be before startsOn.")
    if body.category == Category.transport and body.origin is None:
        raise ProviderError(400, ErrorCode.BAD_REQUEST, "origin is required for transport.")
    if body.providerId is not None and catalog.supplier(body.providerId) is None:
        raise ProviderError(400, ErrorCode.BAD_REQUEST, "Unknown providerId.")


async def _store(
    session: AsyncSession, drafts: list[OfferDraft], now: datetime, ttl: timedelta
) -> list[OfferRow]:
    """Upserts the drafts and returns their current rows. Existing rows keep their
    terms (a search never undoes a price change or a sell-out) apart from refreshing
    an expired quote."""
    if not drafts:
        return []
    columns = [c.key for c in OfferRow.__table__.columns]
    values = [{key: getattr(new_offer(d, now, ttl), key) for key in columns} for d in drafts]
    await session.execute(insert(OfferRow).values(values).on_conflict_do_nothing())
    rows = (
        await session.scalars(
            select(OfferRow)
            .where(OfferRow.id.in_([d.id for d in drafts]))
            .order_by(OfferRow.id)
            .with_for_update()
        )
    ).all()
    for row in rows:
        refresh_if_expired(row, now, ttl)
    return list(rows)


@router.post("/offers/search", response_model_exclude_none=True)
async def search_offers(
    body: SearchRequest, _: Caller, request: Request, session: SessionDep
) -> SearchResponse:
    settings: Settings = request.app.state.settings
    catalog: Catalog = request.app.state.catalog
    _validate(body, catalog)
    state = await load_state(session)
    raise_global_failure(state, settings.retry_after_seconds)
    now = mock_now(state)

    templates = catalog.templates_for(body.category, body.destination, body.origin)
    if body.providerId is not None:
        templates = [t for t in templates if t.supplier == body.providerId]
    # A supplier takes part only where it has inventory for the route, so a failing
    # supplier makes only the searches it serves partial.
    queried = sorted({t.supplier for t in templates})
    behaviors = {s: supplier_behavior(catalog, state, s) for s in queried}
    failed = [s for s in queried if behaviors[s] != SupplierBehavior.NORMAL]

    if any(behaviors[s] == SupplierBehavior.TIMEOUT for s in failed):
        await asyncio.sleep(settings.supplier_timeout_seconds)
    if queried and len(failed) == len(queried):
        await session.rollback()
        if len(queried) == 1 and behaviors[queried[0]] == SupplierBehavior.RATE_LIMITED:
            raise ProviderError(
                429,
                ErrorCode.RATE_LIMITED,
                "The supplier is rate limiting requests.",
                headers={"Retry-After": str(settings.retry_after_seconds)},
            )
        raise ProviderError(503, ErrorCode.PROVIDER_UNAVAILABLE, "No queried supplier responded.")

    drafts = [
        draft
        for t in templates
        if t.supplier not in failed
        and (draft := expand(catalog, t, body.startsOn, body.endsOn, body.travelers)) is not None
    ]
    ttl = timedelta(minutes=settings.quote_ttl_minutes)
    rows = await _store(session, drafts, now, ttl)
    offers = sorted(
        (to_contract(r) for r in rows), key=lambda o: (o.startsAt, o.price.amount, o.id)
    )
    await session.commit()

    warnings = [
        SupplierWarning(
            providerId=s,
            code=FAILURE_WARNINGS[behaviors[s]][0],
            message=FAILURE_WARNINGS[behaviors[s]][1],
        )
        for s in failed
    ]
    return SearchResponse(offers=offers, partial=bool(failed), warnings=warnings, searchedAt=now)


@router.get("/offers/{offerId}", response_model_exclude_none=True)
async def get_offer(offerId: str, _: Caller, request: Request, session: SessionDep) -> Offer:
    settings: Settings = request.app.state.settings
    state = await load_state(session)
    raise_global_failure(state, settings.retry_after_seconds)
    offer = await session.get(OfferRow, offerId, with_for_update=True)
    if offer is None:
        raise ProviderError(404, ErrorCode.NOT_FOUND, "No visible offer exists for this id.")
    record_quote_fetch(offer)
    refresh_if_expired(offer, mock_now(state), timedelta(minutes=settings.quote_ttl_minutes))
    result = to_contract(offer)
    await session.commit()
    return result
