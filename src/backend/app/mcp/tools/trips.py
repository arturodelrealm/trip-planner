import uuid

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel
from starlette.datastructures import State

from app.itinerary import queries as itinerary_queries
from app.itinerary.schemas import ItineraryOut
from app.mcp.access import READ_ONLY, ToolContext, current_user, tool_error
from app.trips import queries as trip_queries
from app.trips.dependencies import trip_not_found
from app.trips.schemas import TripOut


class TripDetailOut(BaseModel):
    trip: TripOut
    itinerary: ItineraryOut


def register(mcp: MCPServer, state: State) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def list_trips(ctx: ToolContext) -> list[TripOut]:
        """Trips you are a member of, with your role on each. Budgets are in USD."""
        async with state.sessionmaker() as session:
            views = await trip_queries.list_trips(session, current_user(ctx).id)
        return [TripOut.model_validate(view) for view in views]

    @mcp.tool(annotations=READ_ONLY)
    async def get_trip(trip_id: uuid.UUID, ctx: ToolContext) -> TripDetailOut:
        """A trip with its itinerary in schedule order. Prices are USD totals for the whole
        party and option. `offer.price` is the last quote, an estimate. Each item's `price`
        is what it counts: the accepted booking price when `price_basis` is confirmed,
        pending or unknown, otherwise the quote. `budget` has exact subtotals per basis,
        the projected total and the budget remaining."""
        async with state.sessionmaker() as session:
            trip = await trip_queries.get_trip(session, trip_id, current_user(ctx).id)
            if trip is None:
                raise tool_error(trip_not_found())
            itinerary = await itinerary_queries.get_itinerary(session, trip_id, state.clock.now())
        return TripDetailOut(
            trip=TripOut.model_validate(trip), itinerary=ItineraryOut.model_validate(itinerary)
        )
