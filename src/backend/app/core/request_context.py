import re
import time
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar, Token

import structlog
from fastapi import Request, Response

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

logger = structlog.get_logger(__name__)

# Follows work across the request -> job hop, where no request id exists any more.
_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def current_correlation_id() -> str | None:
    return _correlation_id.get()


def set_correlation_id(value: str | None) -> Token[str | None]:
    return _correlation_id.set(value)


def reset_correlation_id(token: Token[str | None]) -> None:
    _correlation_id.reset(token)


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "unknown")


async def request_context_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Assigns a request id (reusing a well-formed incoming one), uses it as the
    correlation id, binds both to every log line of the request, and returns the request
    id in the response header."""
    incoming = request.headers.get(REQUEST_ID_HEADER, "")
    request_id = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
    request.state.request_id = request_id
    correlation_token = set_correlation_id(request_id)
    structlog.contextvars.bind_contextvars(request_id=request_id, correlation_id=request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        logger.info(
            "request_completed",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return response
    finally:
        reset_correlation_id(correlation_token)
        structlog.contextvars.unbind_contextvars("request_id", "correlation_id")
