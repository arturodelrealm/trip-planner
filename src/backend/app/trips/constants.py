from enum import StrEnum


class TripRole(StrEnum):
    # Declaration order is the rank: each role includes the permissions of those before it.
    VIEWER = "viewer"
    EDITOR = "editor"
    ORGANIZER = "organizer"

    def at_least(self, minimum: "TripRole") -> bool:
        members = list(TripRole)
        return members.index(self) >= members.index(minimum)


class TripEventKind(StrEnum):
    TRIP_CREATED = "trip_created"
    MEMBER_ADDED = "member_added"
    MEMBER_ROLE_CHANGED = "member_role_changed"
    MEMBER_REMOVED = "member_removed"


# Bounds shared with the provider contract (SearchRequest.travelers), so a saved trip
# can always be searched as-is.
MIN_TRAVELERS = 1
MAX_TRAVELERS = 20
