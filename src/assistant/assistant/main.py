"""The assistant service. It has no database and no access to the application other than its
MCP server, called with the user's own token, so it can never see or do more than the user."""

import asyncio
import logging
import re
import uuid
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx2
import structlog
from fastapi import Depends, FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.sse import EventSourceResponse, ServerSentEvent
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from assistant.agent import GET_TRIP, run_turn
from assistant.config import Settings
from assistant.llm import (
    LLMClient,
    LLMError,
    LLMInvalidResponse,
    LLMRateLimited,
    build_llm_client,
)
from assistant.schemas import (
    ErrorCode,
    ErrorEvent,
    ErrorResponse,
    EventKind,
    MessageRequest,
)

logger = structlog.get_logger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

_LLM_ERRORS: dict[type[LLMError], tuple[ErrorCode, str]] = {
    LLMRateLimited: (
        ErrorCode.LLM_RATE_LIMITED,
        "The assistant's model is busy right now. Try again in a minute.",
    ),
    LLMInvalidResponse: (
        ErrorCode.LLM_INVALID_RESPONSE,
        "The assistant's model gave an unusable answer. Try again or rephrase the question.",
    ),
}


class AssistantError(Exception):
    def __init__(self, code: ErrorCode, message: str, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class TripContext:
    token: str
    trip_detail: dict[str, Any]


def create_app(
    settings: Settings | None = None,
    *,
    llm: LLMClient | None = None,
    mcp_transport: httpx2.AsyncBaseTransport | None = None,
) -> FastAPI:
    """`llm` and `mcp_transport` replace the configured model and the network in tests."""
    settings = settings or Settings()
    _configure_logging(settings)
    app = FastAPI(title="Travel planning assistant", version="0.1.0")
    app.state.settings = settings
    app.state.llm = llm or build_llm_client(settings)
    app.state.mcp_transport = mcp_transport

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        request.state.request_id = request_id
        structlog.contextvars.bind_contextvars(request_id=request_id, correlation_id=request_id)
        try:
            response = await call_next(request)
            response.headers[REQUEST_ID_HEADER] = request_id
            return response
        finally:
            structlog.contextvars.unbind_contextvars("request_id", "correlation_id")

    @app.exception_handler(AssistantError)
    async def _assistant_error(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, AssistantError)
        return _error(request, exc.code, exc.message, exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)
        fields = [
            {"field": ".".join(str(part) for part in error["loc"]), "message": error["msg"]}
            for error in exc.errors()
        ]
        return _error(
            request,
            ErrorCode.VALIDATION_ERROR,
            "The request is invalid; see details.fields.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            details={"fields": fields},
        )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/trips/{trip_id}/messages",
        response_class=EventSourceResponse,
        responses={code: {"model": ErrorResponse} for code in (401, 404, 422, 503)},
    )
    async def post_message(
        body: MessageRequest,
        request: Request,
        context: Annotated[TripContext, Depends(require_trip_access)],
        llm: Annotated[LLMClient, Depends(require_llm)],
    ) -> AsyncIterable[ServerSentEvent]:
        """Streams `tool` events while the assistant checks the trip and its options, then
        one `answer` or `error`. Read-only: nothing here changes the trip."""
        settings: Settings = request.app.state.settings
        try:
            async with (
                asyncio.timeout(settings.assistant_timeout_seconds),
                _connect(request, context.token) as mcp,
            ):
                async for event in run_turn(
                    llm=llm,
                    mcp=mcp,
                    trip_detail=context.trip_detail,
                    history=body.messages,
                    now=datetime.now(UTC),
                    max_tool_calls=settings.assistant_max_tool_calls,
                ):
                    yield ServerSentEvent(event=event.kind, data=event.payload)
        except Exception as exc:
            yield _failure_event(exc)

    return app


def _failure_event(exc: Exception) -> ServerSentEvent:
    # Errors raised inside the MCP session reach us wrapped by its task group.
    cause: BaseException = exc
    while isinstance(cause, BaseExceptionGroup) and len(cause.exceptions) == 1:
        cause = cause.exceptions[0]
    if isinstance(cause, TimeoutError):
        return _error_event(
            ErrorCode.TIMEOUT, "The assistant took too long to answer. Try a narrower question."
        )
    if isinstance(cause, LLMError):
        logger.warning("llm_failed", error=type(cause).__name__, detail=str(cause))
        code, message = _LLM_ERRORS.get(
            type(cause),
            (ErrorCode.LLM_UNAVAILABLE, "The assistant's model is unavailable right now."),
        )
        return _error_event(code, message)
    logger.error("assistant_turn_failed", exc_info=exc)
    return _error_event(ErrorCode.INTERNAL_ERROR, "The assistant failed unexpectedly.")


_bearer = HTTPBearer(auto_error=False)


async def require_trip_access(
    trip_id: uuid.UUID,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> TripContext:
    """Authorizes through the application itself: `get_trip` runs with the user's token and
    answers only for participants, so this service needs no copy of the permission rules."""
    if credentials is None:
        raise _not_authenticated()
    statuses: list[int] = []
    try:
        async with _connect(request, credentials.credentials, statuses) as mcp:
            result = await mcp.call_tool(GET_TRIP, {"trip_id": str(trip_id)})
    except Exception as exc:
        if status.HTTP_401_UNAUTHORIZED in statuses:
            raise _not_authenticated() from exc
        logger.exception("mcp_unavailable")
        raise AssistantError(
            ErrorCode.TOOLS_UNAVAILABLE,
            "The assistant cannot reach the trip data right now.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    if result.is_error or not isinstance(result.structured_content, dict):
        # The same answer for a trip that does not exist and one the user cannot see.
        raise AssistantError(ErrorCode.NOT_FOUND, "Trip not found.", status.HTTP_404_NOT_FOUND)
    return TripContext(token=credentials.credentials, trip_detail=result.structured_content)


def require_llm(request: Request) -> LLMClient:
    llm: LLMClient | None = request.app.state.llm
    if llm is None:
        raise AssistantError(
            ErrorCode.ASSISTANT_NOT_CONFIGURED,
            "The assistant is not configured on this server.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return llm


@asynccontextmanager
async def _connect(
    request: Request, token: str, statuses: list[int] | None = None
) -> AsyncIterator[Client]:
    """An MCP session as the user. The request id travels along so the application's logs
    for these tool calls share it. The MCP client reports an HTTP failure only as a generic
    error, so `statuses` collects the response codes for callers that must tell a 401 apart."""
    settings: Settings = request.app.state.settings

    async def record(response: httpx2.Response) -> None:
        if statuses is not None:
            statuses.append(response.status_code)

    http = httpx2.AsyncClient(
        transport=request.app.state.mcp_transport,
        headers={
            "Authorization": f"Bearer {token}",
            REQUEST_ID_HEADER: request.state.request_id,
        },
        timeout=settings.mcp_timeout_seconds,
        event_hooks={"response": [record]},
    )
    async with http, Client(streamable_http_client(settings.mcp_url, http_client=http)) as client:
        yield client


def _not_authenticated() -> AssistantError:
    return AssistantError(
        ErrorCode.NOT_AUTHENTICATED,
        "Missing, expired, or revoked session token. Sign in again.",
        status.HTTP_401_UNAUTHORIZED,
    )


def _error(
    request: Request,
    code: ErrorCode,
    message: str,
    status_code: int,
    *,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        code=code,
        message=message,
        request_id=getattr(request.state, "request_id", "unknown"),
        details=details,
    )
    return JSONResponse(body.model_dump(mode="json", exclude_none=True), status_code=status_code)


def _error_event(code: ErrorCode, message: str) -> ServerSentEvent:
    return ServerSentEvent(event=EventKind.ERROR, data=ErrorEvent(code=code, message=message))


def _configure_logging(settings: Settings) -> None:
    level = logging.getLevelNamesMapping()[settings.log_level.upper()]
    renderer: structlog.typing.Processor = (
        structlog.processors.JSONRenderer()
        if settings.log_json
        else structlog.dev.ConsoleRenderer()
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=False,
    )
