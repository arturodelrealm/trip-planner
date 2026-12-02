## TASK-1.4 — Seed a demo trip with roles

Evaluated 2026-12-02 against the uncommitted working tree on `feat/us-01-trips` (`README.md`, `src/backend/app/seed.py`, `src/backend/tests/test_seed.py`).

### Artifacts
- [PASS] `src/backend/app/seed.py` — `seed_demo_trip(session, clock) -> bool` added; `_main` calls it after `seed_users` with `SystemClock()` and prints whether the trip was created/repaired or already present.
- [PASS] `src/backend/tests/test_seed.py` — three new tests (create, rerun, interrupted-run repair).
- [PASS] `README.md` — demo-users table column renamed to "Role on the demo trip"; outsider marked as nonparticipant (404); demo trip described.
- [PASS] `epic-1/TASK-1.4-notes.md` — present.

### Acceptance criteria
1. [PASS] One demo trip, organizer/editor/viewer memberships, outsider none, one `trip_created` event — `test_seed_creates_the_demo_trip_with_one_member_per_role`: `select(Trip)...one()`, exact dict equality on memberships (an outsider row would break equality), `select(TripEvent)...one()` with `kind == TripEventKind.TRIP_CREATED`.
2. [PASS] Rerun creates nothing — `test_seeding_the_demo_trip_again_creates_nothing` asserts `False` return and counts `(1, 3, 1)` unchanged.
3. [PASS] Interrupted run restored — `test_seed_restores_a_membership_missing_after_an_interrupted_run` deletes the editor membership, reruns, asserts `True`, editor role restored, counts `(1, 3, 1)` (no second trip or event).
4. [PASS] README lists each user's role on the demo trip (`README.md` demo-users table and the paragraph below it).
5. [PASS] `./task.sh check` exit 0: format-check, lint, typecheck, lint-imports (3 contracts kept), check-migrations (no drift), 74 backend tests passed. Mock, contract, eval, and frontend layers skipped (not bootstrapped).

Extra verification on the local Docker database only:
- `docker compose run --rm -T migrate` twice: both printed `Seed complete: 0 demo user(s) created; demo trip already present.` (the generator had already seeded this database). DB state: 1 trip "Lisbon team offsite", budget `3000.00`, memberships organizer/organizer, editor/editor, viewer/viewer, 1 `trip_created` event.
- Repair path: deleted the viewer membership in the local DB, reran the seed. It printed `demo trip created or repaired`. The next run printed `already present`. Final counts: trips 1, members 3, events 1.

### Specifications
- [PASS] The trip is created through `trips.service.create_trip` with a `TripCreate` (`seed.py` `DEMO_TRIP`). The seed copies no creation logic: validation, the date rule, version 1, the organizer membership, and the event all come from the shared service. This meets the operator's requirement for reusable code.
- [PASS] Data matches the spec: Lisbon and Porto, 2030-06-10 to 2030-06-13, 3 travelers, `Decimal("3000.00")`.
- [PASS] Editor and viewer memberships are checked one by one against the trip's current members, so a partial run converges. The outsider gets nothing.
- [PASS] The lookup matches the name and requires `organizer` to hold the `ORGANIZER` role, so a trip with the same name under another user does not block the seed.
- [PASS] The return value is true only when something was inserted.

### Invariants
- [PASS] Money stays `Decimal`, with no float.
- [PASS] Nothing is reported before it is stored: the seed commits before it returns or prints.
- [PASS] Seed data is not an entry point, so `require_trip_role` does not apply. No provider, MCP, jobs, or `openAPI.json` changes.
- [PASS] `expected_version` does not apply: the seed only creates rows and edits no trip. The direct membership inserts write no event and bump no version. The plan allows this because membership management belongs to US-02.

### Test quality
- [PASS] These mutations would be caught: skipping the existence check (counts and return value), inserting a `Trip` directly without the service (event count), restoring memberships only when the trip is new (repair test), giving the outsider a membership (exact dict), and dropping the organizer membership (dict).
- [WARN] Only the trip name is asserted. A mutation to `DEMO_TRIP` budget, dates, travelers, or destinations would not be caught. The criteria do not require it, and the local DB check shows the right values. LOW.
- [WARN] Nothing tests the claim that a trip with the same name owned by another organizer does not block the seed. Removing the `TripMember.role == ORGANIZER` / `user_id` filter would not be caught. LOW.

### Conventions and quality
- [PASS] Uses the `TripRole` and `TripEventKind` constants, English throughout, no secrets, no schema change (check-migrations reports no drift).
- [PASS] Small diff with no new layers. The clock is injected through the `Clock` protocol.
- [WARN] The seed writes its own join (`Trip` ⋈ `TripMember` filtered by user and role) instead of reusing `trips.queries.list_trips(session, organizer_id)` filtered by name and role. It repeats a small read pattern that the queries module already owns. LOW.
- [WARN] Two concurrent seed runs could each create a demo trip, because there is no unique key. The seed runs once from the `migrate` service, so this is acceptable for demo data. LOW.

### Verdict: PASS

### Recommendations
1. **Reuse the trips query for the lookup.** In `seed.py`, `seed_demo_trip` could find the trip with `next((t for t in await queries.list_trips(session, organizer_id) if t.name == DEMO_TRIP.name and t.role == TripRole.ORGANIZER), None)` instead of its own `select`, so membership-scoped reads stay in `app/trips/queries.py`. Severity: LOW.
2. **Assert the seeded trip's fields.** In `test_seed_creates_the_demo_trip_with_one_member_per_role`, also compare `starts_on`, `ends_on`, `travelers`, `budget_amount == Decimal("3000.00")`, and the ordered destinations against `DEMO_TRIP`. Severity: LOW.
3. **Test the same-name trip owned by someone else.** Before seeding, have `editor` create "Lisbon team offsite" through `create_trip`. Then check that the seed still creates the organizer's demo trip and that the editor's trip has no added members. Severity: LOW.
4. **Concurrent seeding.** Document it as a known limitation, or wrap the seed in an advisory lock if the seed ever runs from more than one process. Severity: LOW.
