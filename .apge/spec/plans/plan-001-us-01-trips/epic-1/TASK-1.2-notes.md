## TASK-1.2 — Generator notes

### Non-obvious choices
- `SessionDep` moved to `app/core/db.py` and `ClockDep` to `app/core/clock.py`, so every router reuses one definition (the auth router now imports them). Follows the operator's rule that reusable code lives in shared modules.
- `service.check_date_range` is a module-level function, so the US-06 edit path can reuse it. Its error uses the same top-level message and `details.fields` shape as the Pydantic validation handler.
- `service.create_trip` takes the validated `TripCreate` rather than a long list of parameters; the seed (TASK-1.4) builds the same schema, so validation applies there too.
- The trip is flushed before its dependent rows: there are no ORM relationships to order the inserts.
- `POST /trips` returns the trip as read back with `queries.get_trip` after commit, so the response reflects stored values (for example `"2500"` → `"2500.00"`).
- The unknown-field case uses `currency`, a field a client could plausibly send, which proves `extra="forbid"`.

### Fixes after the PASS evaluation
- MED-1: `test_the_response_shows_the_stored_trip_not_the_request` uses an insert trigger to prove the response is read back from the database.
- MED-2: `queries.get_trip` uses `populate_existing=True`, so stored values win over objects the session still holds.
- LOW-2/3/4: event payload and timestamps asserted; one shared `VALIDATION_MESSAGE` in `app/core/errors.py`; tests compare against `ErrorCode`.
- Not changed: LOW-1 (rollback after a mid-transaction failure is covered by the single commit; the evaluator verified it manually). `_destinations` takes a list because `list_trips` (TASK-1.3) reuses it.
