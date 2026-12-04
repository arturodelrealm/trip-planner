"""Imports every model module so `Base.metadata` is complete for Alembic and tests."""

from app.auth import models as auth_models
from app.bookings import models as bookings_models
from app.core.db import Base
from app.documents import models as documents_models
from app.itinerary import models as itinerary_models
from app.jobs import models as jobs_models
from app.trips import models as trips_models

__all__ = [
    "Base",
    "auth_models",
    "bookings_models",
    "documents_models",
    "itinerary_models",
    "jobs_models",
    "trips_models",
]
