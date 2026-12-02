## TASK-1.3 — Read trips with authorization (`GET /trips`, `GET /trips/{trip_id}`, `require_trip_role`)

Re-evaluated 2026-12-02 after rework, against the uncommitted working tree on `feat/us-01-trips` (base `4f235d0`). The previous evaluation was FAIL (1 HIGH, 2 LOW).

### Artifacts
- [PASS] `src/backend/app/trips/queries.py` — `get_member_role` (single `trip_members` lookup) and `list_trips` (join on `trip_members` filtered by `user_id`, `populate_existing`). Unchanged by the rework.
- [PASS] `src/backend/app/trips/dependencies.py` — `TripAccess`, `trip_not_found()` (the single 404), and `require_trip_role(min_role)`.
- [PASS] `src/backend/app/core/errors.py` — `ErrorCode.FORBIDDEN`.
- [PASS] `src/backend/app/trips/router.py` — `GET /trips`, `GET /trips/{trip_id}` behind `require_trip_role(TripRole.VIEWER)`; the fallback 404 uses `trip_not_found()`.
- [PASS] `src/backend/tests/test_trips_read.py` — 18 tests pass; shared helpers `auth_headers` and `trip_payload` are in `tests/conftest.py`.

### Acceptance criteria
1. [PASS] Return in another session — `test_organizer_finds_the_saved_trip_after_signing_in_again`: after logout the old token gets 401; the new token lists exactly `[created]` and the detail equals `created`.
2. [PASS] Persistence — `test_a_saved_trip_is_read_back_by_a_new_app_instance`: a new `create_app(settings)` with its own engine; a fresh session reads `Decimal("1234567890.12")`.
3. [PASS] Outsider gets 404, the trip is missing from their list, and the body matches an unknown UUID's (except `request_id`) — `test_nonparticipants_cannot_see_or_find_the_trip`.
4. [PASS] Viewer and editor read the trip with their own role — `test_members_read_the_trip_with_their_own_role`.
5. [PASS] `require_trip_role` unit tests — viewer at EDITOR and editor at ORGANIZER get `FORBIDDEN`; organizer at VIEWER, EDITOR and ORGANIZER gets access (test lines 171-173); outsider gets `NOT_FOUND`.
6. [PASS] Unauthenticated list and detail get 401 `NOT_AUTHENTICATED`.
7. [PASS] Ordering by `starts_on`, then `name` — fixtures are now `A late` (2030-07-01), `B early` and `A early` (2030-06-01), expected `["A early", "B early", "A late"]`. Sorting by name alone gives `A early, A late, B early`, which fails the test. Dropping `name` leaves the June tie to the `Trip.id` UUID tie-breaker, so the test then fails with probability 1/2 (see LOW 1).
8. [PASS] `./task.sh check` exit 0 — ruff "All checks passed!", mypy "no issues found in 44 source files", import-linter 3 contracts KEPT, 71 backend tests passed (was 69; +2 organizer cases). Mock, evals and frontend are skipped because they are not bootstrapped yet.

### Specifications
- [PASS] A nonmember and an unknown trip both go through `get_member_role` returning `None`, then `raise trip_not_found()`. One query, the same status and the same body, so neither the response nor the timing shows whether the trip exists.
- [PASS] 403 `FORBIDDEN` only for participants below `min_role`. They already know the trip exists, so nothing leaks.
- [PASS] 401 comes before any trip lookup: `CurrentUserDep` is a sub-dependency and raises before the dependency body calls `get_member_role`.
- [PASS] `GET /trips` is filtered by membership, carries the caller's role, and returns an empty list when the caller has no trips.
- [PASS] Destinations are returned in position order. A malformed UUID gets 422 `VALIDATION_ERROR`.
- [PASS] If the membership disappears between the check and the read, the router returns the same `trip_not_found()` body.

### Invariants
- [PASS] Inv. 5 — `GET /trips/{trip_id}` is the only trip-scoped route, and it uses `require_trip_role`. Nonparticipants get 404.
- [PASS] Inv. 6 groundwork — the role lookup is a plain query; the import-linter contract that keeps `queries` from importing `service` is KEPT.
- [PASS] Inv. 4 — the budget stays `Decimal` from the database to the response.
- [N/A] Bookings, provider, jobs, versions and documents are not touched. `openAPI.json` is unchanged.

### Test quality
- [PASS] Mutation "`require_trip_role` grants access to nonmembers" is caught by `[outsider-viewer-NOT_FOUND]`. The route-level test would not catch it alone, because `get_trip` also filters by membership.
- [PASS] Mutation "`GET /trips` drops the membership filter" is caught by the outsider `== []` check and by the members `[role]` check.
- [PASS] Mutation "403 or a different body for nonmembers" is caught by the body-equality check.
- [PASS] Mutation "role ranking inverted, or `>` instead of `>=`" is caught by the `at_least` unit test and by the same-role and organizer cases.
- [PASS] Mutation "drop `starts_on` from `ORDER BY`" is now caught every time (previous HIGH resolved).
- [WARN] Mutation "drop `name` from `ORDER BY`" is caught only 50% of the time, because the tie falls to random UUIDs (LOW 1).

### Conventions and quality
- [PASS] Reusable code is shared: one `trip_not_found()` in `app/trips/dependencies.py` used by both call sites (previous LOW resolved). Authorization lives in one dependency, role ranking in `TripRole.at_least`, and test helpers in `conftest.py`.
- [PASS] Constants are used throughout. No new layers, English only, no secrets, no schema change.

### Previous findings
- HIGH (ordering test cannot detect a missing `starts_on`) — RESOLVED.
- LOW (duplicated "Trip not found." error) — RESOLVED.
- LOW (organizer at lower roles not asserted at dependency level) — RESOLVED.

### Verdict: PASS

### Recommendations
1. **Ordering test only probabilistically detects a missing `name` key** — in `test_trips_are_listed_by_start_date_then_name`, the two same-date trips are tied by `Trip.id` (a random UUID) when `name` is dropped, so that mutation is caught half the time. A deterministic option is to assert that the same-date pair sorts by name in two runs with swapped insertion order, or to accept this as is. Severity: LOW.
