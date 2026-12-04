"""add_trip_updated_event_kind

Revision ID: c557b5eb7f08
Revises: ebe486759f50
Create Date: 2026-12-04 01:45:32.294318

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c557b5eb7f08"
down_revision: str | Sequence[str] | None = "ebe486759f50"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_PREVIOUS_KINDS = (
    "trip_created",
    "member_added",
    "member_role_changed",
    "member_removed",
    "item_added",
    "item_removed",
    "booking_requested",
    "booking_status_changed",
)
_KINDS = (*_PREVIOUS_KINDS, "trip_updated")


def _replace_event_kinds(kinds: tuple[str, ...]) -> None:
    # Autogenerate does not detect new values of a non-native enum, so the CHECK
    # constraint is recreated by hand.
    allowed = ", ".join(f"'{kind}'" for kind in kinds)
    op.drop_constraint(op.f("ck_trip_events_trip_event_kind"), "trip_events", type_="check")
    op.create_check_constraint(
        op.f("ck_trip_events_trip_event_kind"), "trip_events", f"kind IN ({allowed})"
    )


def upgrade() -> None:
    """Upgrade schema."""
    _replace_event_kinds(_KINDS)


def downgrade() -> None:
    """Downgrade schema."""
    # Fails while trip_updated events exist; delete them first if a downgrade is ever needed.
    _replace_event_kinds(_PREVIOUS_KINDS)
