import uuid
from datetime import date

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError
from starlette.datastructures import State

from app.core.errors import AppError
from app.mcp.access import READ_ONLY, ToolContext, current_user, tool_error
from app.provider.interface import Category
from app.search import queries as search_queries
from app.search.schemas import SearchOut, SearchRequest
from app.trips.dependencies import trip_not_found


def register(mcp: MCPServer, state: State) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def search_offers(
        trip_id: uuid.UUID,
        category: Category,
        ctx: ToolContext,
        destination: str | None = None,
        origin: str | None = None,
        starts_on: date | None = None,
        ends_on: date | None = None,
        travelers: int | None = None,
    ) -> SearchOut:
        """Searches provider options for a trip, one result group per destination.
        Omitted destination, dates, and travelers default to the trip's; transport needs an
        origin. Offers are estimates, not bookings: `price` is the total for the whole party
        in USD and holds until `valid_until`. A group's `status` is `complete`, `partial`
        (some suppliers did not answer; see `warnings`), `empty`, or `failed` (see
        `error_message`); `searched_at` and `cached` tell how fresh it is."""
        try:
            request = SearchRequest(
                category=category,
                destination=destination,
                origin=origin,
                starts_on=starts_on,
                ends_on=ends_on,
                travelers=travelers,
            )
        except ValidationError as exc:
            raise ToolError(str(exc)) from exc
        try:
            async with state.sessionmaker() as session:
                result = await search_queries.search_trip(
                    session,
                    trip_id=trip_id,
                    user_id=current_user(ctx).id,
                    criteria=search_queries.SearchCriteria(**request.model_dump()),
                    provider=state.travel_provider,
                    cache=state.search_cache,
                    clock=state.clock,
                )
        except AppError as exc:
            raise tool_error(exc) from exc
        if result is None:
            raise tool_error(trip_not_found())
        return SearchOut.model_validate(result)
