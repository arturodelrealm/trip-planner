## TASK-1.2 — Create a trip (`POST /trips`)

Evaluated 2026-12-02 against the uncommitted working tree on `feat/us-01-trips` (base `f4218be`).

### Artifacts
- [PASS] `src/backend/app/trips/schemas.py` — `TripCreate` (`extra="forbid"`, stripped 1–200 char name/destinations, 1–20 destinations, travelers 1–20, `budget_amount: Annotated[MoneyAmount, Field(ge=0)]`), `TripOut` (`budget_amount: MoneyAmount`, `currency: Currency = Currency.USD`).
- [PASS] `src/backend/app/trips/service.py` — `check_date_range` and `create_trip(session, *, creator_id, data, clock) -> uuid.UUID`.
- [PASS] `src/backend/app/trips/queries.py` — `get_trip(session, trip_id, user_id) -> TripView | None`, membership join, destinations ordered by position.
- [PASS] `src/backend/app/trips/router.py` — `POST /trips` → 201 `TripOut` built from `queries.get_trip` after commit.
- [PASS] `src/backend/app/main.py` — router wired.
- [PASS] `src/backend/pyproject.toml` — contract "trips queries do not import trips service" added and KEPT.
- [PASS] `src/backend/tests/test_trips_create.py` — present, 19 test cases.
- [PASS] `app/core/db.py` (`SessionDep`), `app/core/clock.py` (`ClockDep`), `app/auth/router.py` — shared dependency aliases moved to core; auth router reuses them. No behavior change.

### Acceptance criteria
1. [PASS] Happy path — `test_creating_a_trip_saves_it_with_the_creator_as_organizer`: full body equality (stripped name and destinations in order, `role`, `version == 1`, `currency == "USD"`, `budget_amount == "2500.00"`, `created_at` from the frozen clock); DB has one trip, destinations `(0, "Lisbon"), (1, "Porto")`, one organizer membership, one `trip_created` event at version 1 with the creator as actor.
2. [PASS] All 13 listed failures are parametrized (missing/blank name, `[]`, blank destination, ends before start, travelers 0/21, negative budget, 3 decimals, >12 digits, missing budget, unknown field `currency`, malformed date); each asserts 422, `code == "VALIDATION_ERROR"`, the named field with a non-empty message, and zero rows in all four tables.
3. [PASS] `test_a_same_day_trip_is_accepted` → 201.
4. [PASS] `test_budget_round_trips_as_an_exact_decimal`: `"1234567890.12"`, JSON `19.99`, `"0"` → read back from the DB as `Decimal` equal to the expected value and returned as `"1234567890.12"`, `"19.99"`, `"0.00"`.
5. [PASS] `test_creating_a_trip_requires_a_session` → 401 `NOT_AUTHENTICATED`, zero rows.
6. [PASS] `./task.sh check` — contract-unchanged OK, format-check (45 files), ruff clean, mypy clean (42 files), import-linter 3/3 kept, check-migrations no drift, 52 backend tests passed. Mock, evals, frontend skipped (not bootstrapped).

### Specifications
- [PASS] Any authenticated user may create; creator becomes `TripRole.ORGANIZER` (`service.py:56`).
- [PASS] One transaction: trip (version 1, `created_at = clock.now()`), destinations (positions by `enumerate`, stripped by the schema), membership, `trip_created` event (`trip_version = 1`, `actor_id = creator`, `payload = {"name": name}`), single `commit()` at the end (`service.py:67`).
- [PASS] `ends_on < starts_on` → `AppError(VALIDATION_ERROR, 422, details.fields=[{"field": "body.ends_on", ...}])`, raised on the first line of `create_trip`, before any `session.add`.
- [PASS] Money serialized as a two-decimal string; `currency` always `"USD"`.
- [PASS] Probe (temporary test, removed): a `BEFORE INSERT` trigger on `trip_events` raising an exception after the trip and destinations were flushed → request fails, row counts in all four tables remain `[0, 0, 0, 0]`. A partially created trip cannot be committed.
- [PASS] Probe (temporary test, removed): a `BEFORE INSERT` trigger on `trips` rewriting `name` to upper case and `budget + 1` → response `PROBE 2501.00` matched the DB `PROBE 2501.00`. The response reflects what the database holds. This holds only because the session's identity map is weak and the `Trip` instance is out of scope after `create_trip` returns (`expire_on_commit=False`); see Recommendation 2.
- [PASS] Date rule in exactly one app place: `service.check_date_range` is the only comparison of `ends_on`/`starts_on` in `app/` (grep); the DB check constraint `dates_ordered` is the backstop.

### Invariants
- [PASS] Money: `Decimal` end to end via `app/core/money.py` (`MoneyAmount`, `MoneyNumeric`, `Currency`). `app/trips` contains no money parsing, quantizing, formatting, or `float` (grep for `quantize|Decimal(|float` in `app/trips` returns nothing; `queries.py` imports `Decimal` only as a type annotation). Operator requirement met.
- [PASS] Authorization: `POST /trips` requires `CurrentUserDep`; no trip-scoped entry point is added, so `require_trip_role` is not yet applicable (TASK-1.3).
- [PASS] Nothing reported saved before it is: response is built after `commit()` from a fresh query.
- [PASS] `openAPI.json` unchanged; no provider or `provider_mock` usage.
- [N/A] `expected_version` (create only), jobs, bookings, documents.

### Test quality
- [PASS] Failure-path tests assert zero rows across all four tables, not just the status code.
- [PASS] Decimal round-trip reads the stored value back from the DB and checks the type.
- [WARN] No test pins "the response is read back from the database". The mutation `return TripOut(id=trip_id, role=TripRole.ORGANIZER, version=1, created_at=clock.now(), **body.model_dump())` would pass every test, because `MoneyAmount` already quantizes to two decimals and stripped strings match. (Verified to be correct today by the trigger probe above, but not guarded.)
- [WARN] No test exercises the atomicity guarantee (a failure after the trip is flushed leaves nothing). Verified manually by probe.
- [WARN] Happy-path test does not assert the event `payload == {"name": ...}`, the event `created_at`, or `trip.created_at` in the DB; a mutation dropping or changing the payload would slip through.
- [WARN] The `ends-before-start` case cannot distinguish "rejected by the service before adding" from "rejected by the DB constraint", but the latter would produce a 500 and not the 422 shape, so the test does detect removal of the service check.

### Conventions and quality
- [PASS] Layering: router → service (owns the transaction) / queries → models. No repository layer.
- [PASS] `StrEnum`s used for roles, event kind, error code, currency in app code.
- [PASS] English throughout; comments explain reasons, no task ids.
- [WARN] The top-level validation message `"The request is invalid; see details.fields."` is duplicated in `app/core/errors.py:121` and `app/trips/service.py:19`; changing one leaves the two 422 paths inconsistent.
- [WARN] `assert view is not None` in `router.py:24` is control flow that disappears under `python -O`; acceptable for mypy narrowing but a stripped assert would turn a missing row into an `AttributeError`-like failure in validation.
- [WARN] `_destinations` takes a list of trip ids for a single call site with one id (anticipates `list_trips` in TASK-1.3). Minor speculative generality.
- [WARN] Tests compare `body["code"] == "VALIDATION_ERROR"` / `"NOT_AUTHENTICATED"` as literals instead of `ErrorCode.*` (the happy path uses `TripRole.ORGANIZER`); inconsistent with the constants rule.

### Verdict: PASS

### Recommendations
1. **Pin the read-back guarantee in a test** — add a test that proves the response comes from the database, e.g. compare every response field with a fresh `AsyncSession` read of the same trip, or (stronger) the trigger approach used in this evaluation. Without it, building `TripOut` from the request body is an undetected regression. Severity: MED.
2. **Make the read-back independent of identity-map lifetime** — `get_trip` after commit with `expire_on_commit=False` returns stale attributes if anything still holds the `Trip` instance (e.g. a future change that returns the object or logs it). Use `execution_options(populate_existing=True)` in the post-commit read, or `session.expire_all()` before it, so the guarantee does not depend on garbage collection. Severity: MED.
3. **Test atomicity** — add a test that forces a failure after the trip flush (e.g. monkeypatch or a constraint violation on a later row) and asserts zero rows in all four tables. Severity: LOW.
4. **Assert the event payload and timestamps** — in the happy path, check `event.payload == {"name": "Lisbon offsite"}`, `event.created_at == clock.now()`, and `trip.created_at`. Severity: LOW.
5. **Single source for the validation message** — define the top-level validation message once in `app/core/errors.py` and reuse it in `check_date_range`. Severity: LOW.
6. **Use `ErrorCode` constants in test assertions** for consistency with the constants rule. Severity: LOW.
