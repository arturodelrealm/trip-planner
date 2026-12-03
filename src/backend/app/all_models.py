"""Imports every model module so `Base.metadata` is complete for Alembic and tests."""

from app.auth import models as auth_models
from app.core.db import Base
from app.jobs import models as jobs_models
from app.trips import models as trips_models

__all__ = ["Base", "auth_models", "jobs_models", "trips_models"]
