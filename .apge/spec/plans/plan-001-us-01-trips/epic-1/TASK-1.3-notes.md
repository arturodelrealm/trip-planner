## TASK-1.3 — Generator notes

### Non-obvious choices
- `require_trip_role` is in `app/trips/dependencies.py` (it needs `trip_members`; `app.core` may not import feature modules). The role lookup is the plain query `queries.get_member_role`, so MCP tools can reuse the same check without FastAPI.
- `GET /trips/{id}` still handles `get_trip` returning `None` (404): a membership could disappear between the authorization check and the read.
- `list_trips` adds `Trip.id` as a final sort key so ties are deterministic.
- Shared test helpers (`auth_headers`, `trip_payload`) moved to `tests/conftest.py`; `test_trips_create.py` uses them.
- The persistence test builds a second app with `create_app(settings)` (new engine and pool) and reads the trip through both the API and a fresh session. A real process restart is checked manually during the final compose verification.
- `TripRole.at_least` is now unit-tested directly (a LOW finding from TASK-1.1).

### Rework after FAIL
- HIGH: the ordering test now uses names that disagree with date order (`A early`, `B early`, `A late`), so a name-only or date-only sort fails it.
- LOW: one `trip_not_found()` in `app/trips/dependencies.py`, used by the dependency and the router; later trip-scoped endpoints reuse it.
- LOW: `require_trip_role` tests include the organizer at VIEWER, EDITOR, and ORGANIZER.
