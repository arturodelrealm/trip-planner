from collections.abc import Mapping

from app.core.config import Settings
from app.jobs.service import Registration


def build_registry(settings: Settings) -> Mapping[str, Registration]:
    """Maps each production job kind to its handler. Settings are passed in so handlers can be
    built with their configuration; no production kind exists yet."""
    return {}
