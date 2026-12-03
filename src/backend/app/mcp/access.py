from typing import Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from starlette.requests import Request

from app.auth.queries import CurrentUser
from app.core.errors import AppError

ToolContext = Context[Any, Request]

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)


def current_user(ctx: ToolContext) -> CurrentUser:
    """The user the HTTP guard authenticated for this request."""
    request = ctx.request_context.request
    if request is None:
        raise ToolError("No authenticated request.")
    user: CurrentUser = request.state.current_user
    return user


def tool_error(error: AppError) -> ToolError:
    """Reports a domain error to the model with the same wording the REST API uses."""
    fields = (error.details or {}).get("fields", [])
    if not fields:
        return ToolError(error.message)
    return ToolError("; ".join(f"{field['field']}: {field['message']}" for field in fields))
