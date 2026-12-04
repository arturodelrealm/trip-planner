from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.auth.router import router as auth_router
from app.bookings.router import router as bookings_router
from app.core.clock import SystemClock
from app.core.config import Settings
from app.core.db import create_engine, create_sessionmaker
from app.core.errors import register_exception_handlers
from app.core.health import router as health_router
from app.core.logging import configure_logging
from app.core.request_context import request_context_middleware
from app.documents.router import router as documents_router
from app.documents.storage import build_document_storage
from app.itinerary.router import router as itinerary_router
from app.mcp.server import build_mcp_app
from app.provider.factory import build_travel_provider
from app.search.cache import SearchCache
from app.search.router import router as search_router
from app.trips.router import router as trips_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings)
    engine = create_engine(settings.database_url)
    travel_provider, close_travel_provider = build_travel_provider(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with mcp_session_manager.run():
            yield
        await close_travel_provider()
        await engine.dispose()

    app = FastAPI(title="Travel planning API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = create_sessionmaker(engine)
    app.state.travel_provider = travel_provider
    app.state.close_travel_provider = close_travel_provider
    app.state.search_cache = SearchCache(settings.search_cache_ttl_seconds)
    app.state.clock = SystemClock()
    app.state.document_storage = build_document_storage(settings)
    mcp_session_manager, mcp_app = build_mcp_app(app.state)

    app.middleware("http")(request_context_middleware)
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(trips_router)
    app.include_router(search_router)
    app.include_router(itinerary_router)
    app.include_router(bookings_router)
    app.include_router(documents_router)
    app.mount("/mcp", mcp_app)
    return app
