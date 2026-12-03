from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from provider_mock import bookings, control, offers
from provider_mock.catalog import load_catalog
from provider_mock.db import prepare_database
from provider_mock.errors import register_exception_handlers
from provider_mock.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await prepare_database(engine)
        yield
        await engine.dispose()

    app = FastAPI(
        title="Travel provider mock",
        description=(
            "Implements openAPI.json under /v1. The /_control endpoints are not part of the "
            "contract; they exist for live sessions and tests."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.catalog = load_catalog(settings.catalog_path)
    app.state.engine = engine
    app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)

    register_exception_handlers(app)
    app.include_router(offers.router)
    app.include_router(bookings.router)
    app.include_router(control.router)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
