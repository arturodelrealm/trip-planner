import uuid
from datetime import datetime

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel
from starlette.datastructures import State

from app.core.money import MoneyAmount
from app.itinerary import queries as itinerary_queries
from app.itinerary.schemas import BudgetOut, IssueOut
from app.mcp.access import READ_ONLY, ToolContext, current_user, tool_error
from app.planning.itinerary import PriceBasis
from app.provider.interface import Category
from app.trips import queries as trip_queries
from app.trips.dependencies import trip_not_found


class BudgetLineOut(BaseModel):
    item_id: uuid.UUID
    title: str
    category: Category
    price_basis: PriceBasis
    price: MoneyAmount
    quoted_price: MoneyAmount
    valid_until: datetime


class BudgetDetailOut(BaseModel):
    lines: list[BudgetLineOut]
    budget: BudgetOut


def register(mcp: MCPServer, state: State) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def get_itinerary_issues(trip_id: uuid.UUID, ctx: ToolContext) -> list[IssueOut]:
        """Problems in the trip's itinerary right now: expired quotes, unavailable offers,
        overlapping schedules, and a projected total over the budget. An empty list means
        none were found."""
        async with state.sessionmaker() as session:
            role = await trip_queries.get_member_role(session, trip_id, current_user(ctx).id)
            if role is None:
                raise tool_error(trip_not_found())
            itinerary = await itinerary_queries.get_itinerary(session, trip_id, state.clock.now())
        return [IssueOut.model_validate(issue) for issue in itinerary.issues]

    @mcp.tool(annotations=READ_ONLY)
    async def get_budget(trip_id: uuid.UUID, ctx: ToolContext) -> BudgetDetailOut:
        """The trip's costs against its budget, in USD. Each line's `price` is what the item
        counts: the accepted booking price when `price_basis` is confirmed, pending or
        unknown, otherwise `quoted_price`, the last quote, which is an estimate and not
        guaranteed. Prices are totals for the whole party and option. Subtotals and totals
        are exact; `budget_remaining` is negative when over budget; `projected_per_traveler`
        is rounded for display only."""
        async with state.sessionmaker() as session:
            role = await trip_queries.get_member_role(session, trip_id, current_user(ctx).id)
            if role is None:
                raise tool_error(trip_not_found())
            itinerary = await itinerary_queries.get_itinerary(session, trip_id, state.clock.now())
        lines = [
            BudgetLineOut(
                item_id=item.id,
                title=item.offer.title,
                category=item.offer.category,
                price_basis=item.price_basis,
                price=item.price,
                quoted_price=item.offer.price,
                valid_until=item.offer.valid_until,
            )
            for item in itinerary.items
        ]
        return BudgetDetailOut(lines=lines, budget=BudgetOut.model_validate(itinerary.budget))
