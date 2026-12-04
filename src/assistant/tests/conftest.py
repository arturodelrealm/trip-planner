"""A small stand-in for the application's MCP server, reached over HTTP the way the service
reaches the real one: bearer token checked on every request, read-only tools, and the same
"Trip not found." error for trips the user cannot see."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx2
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

TOKEN = "participant-token"
TRIP_ID = "019bf480-f5de-4d93-a804-7f9e221bd700"
OTHER_TRIP_ID = "00000000-0000-0000-0000-000000000000"
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False)

OFFER: dict[str, Any] = {
    "id": "cordillera-valpo-hostel-2453935ca2",
    "provider_id": "cordillera",
    "category": "accommodation",
    "title": "Valparaíso Harbor Hostel",
    "description": "Dorms and private rooms by the port.",
    "destination": "Valparaíso",
    "origin": None,
    "starts_at": "2031-01-12T15:00:00-03:00",
    "ends_at": "2031-01-14T11:00:00-03:00",
    "travelers": 3,
    "price": "340.00",
    "currency": "USD",
    "revision": "r1",
    "available": True,
    "valid_until": "2031-01-01T12:00:00Z",
    "restrictions": [],
}

TRIP_DETAIL = {
    "trip": {
        "id": TRIP_ID,
        "name": "Valparaíso weekend",
        "destinations": ["Valparaíso"],
        "starts_on": "2031-01-12",
        "ends_on": "2031-01-14",
        "travelers": 3,
        "budget_amount": "1000.00",
        "currency": "USD",
        "version": 3,
        "role": "viewer",
    },
    "itinerary": {"trip_version": 3, "items": [], "issues": [], "budget": {}},
}


@dataclass
class FakeApplication:
    """Records what reached the MCP server, so tests can tell what the assistant did."""

    calls: list[str] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)


def build_mcp(application: FakeApplication) -> MCPServer:
    mcp = MCPServer("fake-travel-planner")

    @mcp.tool(annotations=READ_ONLY)
    async def get_trip(trip_id: str) -> dict[str, Any]:
        """The trip and its itinerary."""
        application.calls.append("get_trip")
        if trip_id != TRIP_ID:
            raise ToolError("Trip not found.")
        return TRIP_DETAIL

    @mcp.tool(annotations=READ_ONLY)
    async def search_offers(trip_id: str, category: str) -> dict[str, Any]:
        """Search offers for the trip."""
        application.calls.append("search_offers")
        return {
            "trip_id": trip_id,
            "category": category,
            "results": [
                {
                    "destination": "Valparaíso",
                    "status": "complete",
                    "searched_at": "2031-01-01T11:45:00Z",
                    "cached": False,
                    "offers": [OFFER],
                    "warnings": [],
                    "retry_after": None,
                    "error_message": None,
                    "provider_request_id": "req-1",
                }
            ],
        }

    @mcp.tool()
    async def add_item(trip_id: str, offer_id: str) -> str:
        """Not read-only: the assistant must never offer or call it."""
        application.calls.append("add_item")
        return json.dumps({"added": offer_id})

    return mcp


@asynccontextmanager
async def mcp_transport(application: FakeApplication) -> AsyncIterator[httpx2.ASGITransport]:
    mcp = build_mcp(application)
    http_app = mcp.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    async def guard(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = dict(Request(scope).headers)
            application.headers.append(headers)
            if headers.get("authorization") != f"Bearer {TOKEN}":
                await JSONResponse({"code": "NOT_AUTHENTICATED"}, status_code=401)(
                    scope, receive, send
                )
                return
        await http_app(scope, receive, send)

    app: ASGIApp = guard
    async with mcp.session_manager.run():
        yield httpx2.ASGITransport(app=app)
