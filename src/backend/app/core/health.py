from pathlib import Path
from typing import Annotated

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

router = APIRouter(tags=["health"])


def _expected_revisions() -> set[str]:
    return set(ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_heads())


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Does not touch dependencies."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(session: Annotated[AsyncSession, Depends(get_session)]) -> JSONResponse:
    """Readiness: the database is reachable and its schema is at the latest migration."""
    try:
        applied = set(
            (await session.scalars(text("SELECT version_num FROM alembic_version"))).all()
        )
    except SQLAlchemyError:
        return JSONResponse(
            {"status": "unavailable", "database": "unreachable or not migrated"}, status_code=503
        )
    expected = _expected_revisions()
    if applied != expected:
        return JSONResponse(
            {
                "status": "unavailable",
                "database": "migrations pending",
                "applied": sorted(applied),
                "expected": sorted(expected),
            },
            status_code=503,
        )
    return JSONResponse({"status": "ok"})
