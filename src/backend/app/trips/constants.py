from enum import StrEnum


class TripRole(StrEnum):
    # Declaration order is the rank: each role includes the permissions of those before it.
    VIEWER = "viewer"
    EDITOR = "editor"
    ORGANIZER = "organizer"

    @property
    def rank(self) -> int:
        return list(TripRole).index(self)

    def at_least(self, minimum: "TripRole") -> bool:
        return self.rank >= minimum.rank


class TripEventKind(StrEnum):
    TRIP_CREATED = "trip_created"
    TRIP_UPDATED = "trip_updated"
    MEMBER_ADDED = "member_added"
    MEMBER_ROLE_CHANGED = "member_role_changed"
    MEMBER_REMOVED = "member_removed"
    ITEM_ADDED = "item_added"
    ITEM_REMOVED = "item_removed"
    BOOKING_REQUESTED = "booking_requested"
    BOOKING_STATUS_CHANGED = "booking_status_changed"


# Bounds shared with the provider contract (SearchRequest.travelers), so a saved trip
# can always be searched as-is.
MIN_TRAVELERS = 1
MAX_TRAVELERS = 20
