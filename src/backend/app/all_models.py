"""Imports every model module so `Base.metadata` is complete for Alembic and tests."""

from app.auth import models as auth_models
from app.core.db import Base

__all__ = ["Base", "auth_models"]
