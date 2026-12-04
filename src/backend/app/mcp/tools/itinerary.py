import uuid

from mcp.server.mcpserver import MCPServer
from starlette.datastructures import State

from app.itinerary import queries as itinerary_queries
from app.itinerary.schemas import IssueOut
from app.mcp.access import READ_ONLY, ToolContext, current_user, tool_error
from app.trips import queries as trip_queries
from app.trips.dependencies import trip_not_found


def register(mcp: MCPServer, state: State) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def get_itinerary_issues(trip_id: uuid.UUID, ctx: ToolContext) -> list[IssueOut]:
        """Problems in the trip's itinerary right now: expired quotes, unavailable offers,
        and overlapping schedules. An empty list means none were found."""
        async with state.sessionmaker() as session:
            role = await trip_queries.get_member_role(session, trip_id, current_user(ctx).id)
            if role is None:
                raise tool_error(trip_not_found())
            itinerary = await itinerary_queries.get_itinerary(session, trip_id, state.clock.now())
        return [IssueOut.model_validate(issue) for issue in itinerary.issues]
