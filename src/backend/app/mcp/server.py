"""Read-only MCP server for the assistant, mounted in the API at `/mcp/`."""

from mcp.server.mcpserver import MCPServer
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import State
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.auth.dependencies import not_authenticated
from app.auth.queries import get_user_by_session_token
from app.mcp.tools import itinerary, search, trips

# A new feature adds its tools in `tools/<feature>.py` and one entry here. Every tool must
# stay read-only and call queries only.
TOOL_MODULES = (trips, itinerary, search)

INSTRUCTIONS = (
    "Read-only access to the trips the signed-in user belongs to. Prices are USD estimates "
    "for the whole party, never bookings; nothing here changes a trip."
)


def build_mcp_app(state: State) -> tuple[StreamableHTTPSessionManager, ASGIApp]:
    """Returns the session manager, which the API lifespan must run, and the ASGI app."""
    mcp = MCPServer("travel-planner", instructions=INSTRUCTIONS)
    for module in TOOL_MODULES:
        module.register(mcp, state)
    http_app = mcp.streamable_http_app(
        streamable_http_path="/",
        # Every request stands alone, so any API replica can answer it.
        stateless_http=True,
        json_response=True,
        # Internal endpoint behind bearer auth; the SDK's host check would reject the
        # compose service name.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return mcp.session_manager, _require_session(http_app, state)


def _require_session(app: ASGIApp, state: State) -> ASGIApp:
    """Authenticates every MCP request as the acting user, with the same 401 as REST.
    The SDK's own auth expects an OAuth server, which this application does not have."""

    async def guard(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        scheme, _, token = Request(scope).headers.get("authorization", "").partition(" ")
        user = None
        if scheme.lower() == "bearer" and token:
            async with state.sessionmaker() as session:
                user = await get_user_by_session_token(session, token, state.clock.now())
        if user is None:
            raise not_authenticated()
        scope.setdefault("state", {})["current_user"] = user
        await app(scope, receive, send)

    return guard
