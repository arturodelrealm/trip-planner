from collections.abc import Mapping
from datetime import date
from enum import StrEnum
from typing import Any

import structlog
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.request_context import get_request_id

logger = structlog.get_logger(__name__)


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_AUTHENTICATED = "NOT_AUTHENTICATED"
    FORBIDDEN = "FORBIDDEN"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    USERNAME_TAKEN = "USERNAME_TAKEN"
    NOT_FOUND = "NOT_FOUND"
    ALREADY_MEMBER = "ALREADY_MEMBER"
    MEMBER_NOT_FOUND = "MEMBER_NOT_FOUND"
    ORGANIZER_MEMBERSHIP_LOCKED = "ORGANIZER_MEMBERSHIP_LOCKED"
    VERSION_CONFLICT = "VERSION_CONFLICT"
    ITEM_NOT_FOUND = "ITEM_NOT_FOUND"
    ITEM_ALREADY_IN_ITINERARY = "ITEM_ALREADY_IN_ITINERARY"
    OFFER_NOT_FOUND = "OFFER_NOT_FOUND"
    OFFER_UNAVAILABLE = "OFFER_UNAVAILABLE"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    BOOKING_NOT_FOUND = "BOOKING_NOT_FOUND"
    OFFER_CHANGED = "OFFER_CHANGED"
    ITEM_HAS_ACTIVE_BOOKING = "ITEM_HAS_ACTIVE_BOOKING"
    BOOKING_INTENT_CONFLICT = "BOOKING_INTENT_CONFLICT"
    BOOKING_CHECK_NOT_ALLOWED = "BOOKING_CHECK_NOT_ALLOWED"
    DOCUMENT_NOT_FOUND = "DOCUMENT_NOT_FOUND"
    DOCUMENT_NOT_READY = "DOCUMENT_NOT_READY"
    DOCUMENT_RETRY_NOT_ALLOWED = "DOCUMENT_RETRY_NOT_ALLOWED"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    HTTP_ERROR = "HTTP_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


VALIDATION_MESSAGE = "The request is invalid; see details.fields."


class AppError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int,
        *,
        details: dict[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details
        self.headers = headers


def field_error(field: str, message: str) -> AppError:
    """A 422 for a business rule on one request field, in the same shape as schema errors."""
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        VALIDATION_MESSAGE,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        details={"fields": [{"field": field, "message": message}]},
    )


def check_date_range(starts_on: date, ends_on: date) -> None:
    """Shared by every request that takes a date window: trip writes and searches."""
    if ends_on < starts_on:
        raise field_error("body.ends_on", "The end date must be on or after the start date.")


class ErrorResponse(BaseModel):
    code: ErrorCode
    message: str
    request_id: str
    details: dict[str, Any] | None = None


def _error_response(
    request: Request,
    *,
    code: ErrorCode,
    message: str,
    status_code: int,
    details: dict[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        code=code, message=message, request_id=get_request_id(request), details=details
    )
    return JSONResponse(
        body.model_dump(mode="json", exclude_none=True),
        status_code=status_code,
        headers=headers,
    )


async def _handle_app_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return _error_response(
        request,
        code=exc.code,
        message=exc.message,
        status_code=exc.status_code,
        details=exc.details,
        headers=exc.headers,
    )


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    fields = [
        {"field": ".".join(str(part) for part in error["loc"]), "message": error["msg"]}
        for error in exc.errors()
    ]
    return _error_response(
        request,
        code=ErrorCode.VALIDATION_ERROR,
        message=VALIDATION_MESSAGE,
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        details={"fields": fields},
    )


_HTTP_STATUS_CODES = {
    status.HTTP_404_NOT_FOUND: ErrorCode.NOT_FOUND,
    status.HTTP_405_METHOD_NOT_ALLOWED: ErrorCode.METHOD_NOT_ALLOWED,
}


async def _handle_http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    return _error_response(
        request,
        code=_HTTP_STATUS_CODES.get(exc.status_code, ErrorCode.HTTP_ERROR),
        message=str(exc.detail),
        status_code=exc.status_code,
        headers=exc.headers,
    )


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_error", request_id=get_request_id(request))
    return _error_response(
        request,
        code=ErrorCode.INTERNAL_ERROR,
        message="Unexpected error. Quote the request id when reporting it.",
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
