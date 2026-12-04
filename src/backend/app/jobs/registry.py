from collections.abc import Mapping
from functools import partial

from app.bookings.handlers import check_booking, submit_booking
from app.core.clock import Clock
from app.core.config import Settings
from app.documents.constants import DOCUMENT_MAX_ATTEMPTS
from app.documents.handlers import generate_document
from app.documents.rendering import build_document_renderer
from app.documents.storage import build_document_storage
from app.jobs.constants import JobKind
from app.jobs.service import Registration
from app.provider.interface import TravelProvider


def build_registry(
    settings: Settings, provider: TravelProvider, clock: Clock
) -> Mapping[str, Registration]:
    """Maps each production job kind to its handler, bound to the worker's provider, clock and
    settings."""
    renderer = build_document_renderer(settings)
    storage = build_document_storage(settings)
    return {
        JobKind.SUBMIT_BOOKING: Registration(
            handler=partial(submit_booking, provider=provider, clock=clock, settings=settings)
        ),
        JobKind.CHECK_BOOKING: Registration(
            handler=partial(check_booking, provider=provider, clock=clock, settings=settings)
        ),
        JobKind.GENERATE_DOCUMENT: Registration(
            handler=partial(generate_document, renderer=renderer, storage=storage, clock=clock),
            max_attempts=DOCUMENT_MAX_ATTEMPTS,
        ),
    }
