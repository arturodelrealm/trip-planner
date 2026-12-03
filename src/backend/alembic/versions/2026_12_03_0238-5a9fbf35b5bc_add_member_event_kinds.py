"""add_member_event_kinds

Revision ID: 5a9fbf35b5bc
Revises: 5996e0b75a5f
Create Date: 2026-12-03 02:38:23.827188

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5a9fbf35b5bc"
down_revision: str | Sequence[str] | None = "5996e0b75a5f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_PREVIOUS_KINDS = ("trip_created",)
_KINDS = (*_PREVIOUS_KINDS, "member_added", "member_role_changed", "member_removed")


def _sql(kinds: tuple[str, ...]) -> str:
    return ", ".join(f"'{kind}'" for kind in kinds)


def upgrade() -> None:
    """Upgrade schema."""
    # Autogenerate does not detect new values of a non-native enum, so the CHECK
    # constraint is recreated by hand.
    op.drop_constraint(op.f("ck_trip_events_trip_event_kind"), "trip_events", type_="check")
    op.create_check_constraint(
        op.f("ck_trip_events_trip_event_kind"), "trip_events", f"kind IN ({_sql(_KINDS)})"
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Fails while member events exist; delete them first if a downgrade is ever needed.
    op.drop_constraint(op.f("ck_trip_events_trip_event_kind"), "trip_events", type_="check")
    op.create_check_constraint(
        op.f("ck_trip_events_trip_event_kind"),
        "trip_events",
        f"kind IN ({_sql(_PREVIOUS_KINDS)})",
    )
