# Epic 1 — Trips end to end (US-01)

## Execution order

```text
TASK-1.1 schema ─▶ TASK-1.2 create ─▶ TASK-1.3 read + require_trip_role ─▶ TASK-1.4 seed
                                                        │
                                                        └─▶ TASK-1.5 frontend bootstrap + login ─▶ TASK-1.6 trips UI
```

---

### TASK-1.1 — Trip schema and migration

**Serves:** US-01 criteria 1 and 3 (structure that persists destinations, dates, budget, membership).

**Context for agent:**
`docs/architecture.md` §5, §6. One SQLAlchemy model per file, `lazy="raise"` on relationships, `Mapped[...]` typing. Follow `app/auth/models/` and `app/all_models.py`.

**What to build:**
- `src/backend/app/core/money.py`: `Currency` `StrEnum` (`USD`), `MoneyNumeric` (SQLAlchemy `Numeric(12, 2, asdecimal=True)`), and `MoneyAmount` (Pydantic `Annotated[Decimal, ...]`: `max_digits=12`, `decimal_places=2`, JSON-serialized as a string with exactly two decimals). Shared by every module that handles prices; no arithmetic helpers yet.
- `src/backend/app/trips/__init__.py`
- `src/backend/app/trips/constants.py`: `TripRole` (`viewer`, `editor`, `organizer`) with a rank so `role.at_least(min_role)` (or equivalent) works; `TripEventKind` with `TRIP_CREATED = "trip_created"`.
- `src/backend/app/trips/models/{trip,trip_destination,trip_member,trip_event}.py` and `models/__init__.py` re-exporting `Trip`, `TripDestination`, `TripMember`, `TripEvent`.
- Register `app.trips.models` in `src/backend/app/all_models.py`.
- Migration generated with `./task.sh makemigration MSG='create trips destinations members events'`, then reviewed.
- `pyproject.toml` import-linter: add `app.trips` to the `app.core` forbidden list.

**Specifications:**
- `trips`: `id` UUID PK; `name` varchar(200); `starts_on`, `ends_on` date; `travelers` int; `budget_amount` via `MoneyNumeric` (`NUMERIC(12,2)` mapped to `Decimal`); `version` int not null default 1; `created_at` timestamptz. Check constraints: `ends_on >= starts_on`, `travelers BETWEEN 1 AND 20`, `budget_amount >= 0`.
- `trip_destinations`: `id` UUID PK; `trip_id` FK; `position` int (0-based); `name` varchar(200). Unique `(trip_id, position)`.
- `trip_members`: `id` UUID PK; `trip_id` FK; `user_id` FK `users.id` (indexed); `role` varchar with a check constraint limited to `TripRole` values. Unique `(trip_id, user_id)`.
- `trip_events`: `id` bigint identity PK; `trip_id` FK; `trip_version` int; `kind` varchar with a check constraint limited to `TripEventKind` values; `actor_id` FK `users.id`; `payload` jsonb not null; `created_at` timestamptz. Index on `(trip_id, id)`. Append-only: no update or delete code paths.
- Relationships, if any, use `lazy="raise"`.
- The migration's `downgrade` drops what `upgrade` creates.

**Acceptance criteria:**
1. `tests/test_money.py`: `MoneyAmount` accepts `"10"`, `"10.5"`, `19.99` and serializes `"10.00"`, `"10.50"`, `"19.99"`; rejects 3 decimals and more than 12 digits; never produces a float.
2. `tests/test_trip_schema.py` proves the database rejects (IntegrityError) a trip with `ends_on < starts_on`, `travelers = 0`, `travelers = 21`, negative budget; a duplicate `(trip_id, user_id)` membership; an unknown role.
3. `./task.sh check-migrations` passes (upgrade to head, `alembic check` reports no drift).
4. The generated migration is reviewed: no hand-written file, constraint names follow the naming convention.
5. `./task.sh lint-imports` passes with the new contracts.
6. `./task.sh check` passes.

**Dependencies:** None

---

### TASK-1.2 — Create a trip (`POST /trips`)

**Serves:** US-01 criteria 1 and 4.

**Context for agent:**
`plan.md` "Decisions" (validation split, API surface). Router → service (owns the transaction) → models. Existing error shape in `app/core/errors.py`. Clock injected via `get_clock`.

**What to build:**
- `app/trips/schemas.py`: `TripCreate` (shape rules from `plan.md`; `budget_amount: MoneyAmount` plus `ge=0`), `TripOut` (`budget_amount: MoneyAmount`, `currency: Currency`). No money parsing or formatting code in `app/trips`.
- `app/trips/service.py`: `create_trip(session, *, creator_id, data, clock) -> uuid.UUID`.
- `app/trips/queries.py`: `get_trip(session, trip_id, user_id) -> TripView | None` (trip + ordered destinations + caller role; `None` if not a member).
- `app/trips/router.py`: `POST /trips` → 201 `TripOut`, built from `queries.get_trip` after commit.
- Wire the router in `app/main.py`.
- `pyproject.toml` import-linter: add contract "app.trips.queries does not import app.trips.service" (moved from TASK-1.1, where the module did not exist yet).

**Specifications:**
- Any authenticated user may create; the creator becomes `organizer`.
- One transaction: trip (`version = 1`, `created_at = clock.now()`), destinations (positions 0..n-1 in request order, stripped), organizer membership, `trip_created` event (`trip_version = 1`, `actor_id = creator`, `payload = {"name": name}`).
- `ends_on < starts_on` → 422 `VALIDATION_ERROR`, `details.fields = [{"field": "body.ends_on", "message": "..."}]`, raised before anything is added to the session.
- Money serializes as a string with two decimals (`"2500"` in → `"2500.00"` out), because the response is read back from the database.
- `currency` is always `"USD"`.

**Acceptance criteria (tests in `tests/test_trips_create.py`):**
1. Happy path: 201; body matches input (destinations in order, stripped), `role == "organizer"`, `version == 1`, `currency == "USD"`; database has the trip, its destinations, one organizer membership, and one `trip_created` event at version 1.
2. Each failure returns 422 `VALIDATION_ERROR` naming the field in `details.fields`, and no row is created in `trips`, `trip_destinations`, `trip_members`, `trip_events`: missing name; blank name; no destinations (`[]`); a blank destination; `ends_on < starts_on`; `travelers = 0`; `travelers = 21`; negative budget; budget with 3 decimals; budget over 12 digits; missing budget; unknown field; malformed date.
3. `ends_on == starts_on` (same-day trip) is accepted.
4. Budget Decimal round-trip: `"1234567890.12"` and JSON number `19.99` are stored as exactly `Decimal("1234567890.12")` / `Decimal("19.99")` (read from the DB) and returned as the same strings; `"0"` returns `"0.00"`.
5. Unauthenticated `POST /trips` → 401 `NOT_AUTHENTICATED`, no row created.
6. `./task.sh check` passes.

**Dependencies:** TASK-1.1

---

### TASK-1.3 — Read trips with authorization (`GET /trips`, `GET /trips/{trip_id}`, `require_trip_role`)

**Serves:** US-01 criteria 2 and 3; shared authorization for every later trip-scoped entry point.

**Context for agent:**
`docs/architecture.md` §5. Nonparticipants get 404, not 403.

**What to build:**
- `app/trips/queries.py`: `get_member_role(session, trip_id, user_id) -> TripRole | None`; `list_trips(session, user_id) -> list[TripView]`.
- `app/trips/dependencies.py`: `require_trip_role(min_role: TripRole)` returning a dependency that reads the `trip_id: uuid.UUID` path parameter and the current user, and returns a small `TripAccess(trip_id, user, role)`.
- `app/core/errors.py`: `ErrorCode.FORBIDDEN`.
- `app/trips/router.py`: `GET /trips`, `GET /trips/{trip_id}` (`require_trip_role(TripRole.VIEWER)`).

**Specifications:**
- `require_trip_role`: no membership or unknown trip → 404 `NOT_FOUND` with an identical body; role below `min_role` → 403 `FORBIDDEN`; otherwise returns access. Unauthenticated → 401 (from `get_current_user`, before any trip lookup).
- `GET /trips` returns only trips where the caller has a membership, each with the caller's role, ordered by `starts_on`, then `name`. Empty list when none.
- `GET /trips/{trip_id}` returns `TripOut` with destinations by position.
- Malformed UUID → 422 (FastAPI path validation).

**Acceptance criteria (tests in `tests/test_trips_read.py`):**
1. Return in another session: organizer logs in, creates a trip, logs out (token revoked), logs in again with a new token; `GET /trips` contains the trip and `GET /trips/{id}` returns identical saved data.
2. Persistence: after creating a trip, a new app instance from `create_app(settings)` (new engine) and a fresh login read the same trip back; a fresh `AsyncSession` reads the same row values, including `Decimal` budget.
3. Outsider (authenticated, no membership) gets 404 on `GET /trips/{id}` and does not see it in `GET /trips`; an unknown UUID gives the same 404 body (except `request_id`).
4. Viewer and editor members (memberships inserted in test setup) can read the trip and see their own role.
5. `require_trip_role` unit-level tests: viewer below `EDITOR` → 403 `FORBIDDEN`; organizer satisfies every role; nonmember → 404.
6. Unauthenticated `GET /trips` and `GET /trips/{id}` → 401.
7. `GET /trips` ordering by `starts_on`, then `name`.
8. `./task.sh check` passes.

**Dependencies:** TASK-1.2

---

### TASK-1.4 — Seed a demo trip with roles

**Serves:** US-01 criterion 2 (demonstrable), role testability for later stories; `.claude/rules/test-identities.md`.

**What to build:**
- `app/seed.py`: `seed_demo_trip(session, clock)` called from `_main` after `seed_users`.
- README: demo users note states which roles each user has on the demo trip.

**Specifications:**
- If `organizer` has no trip named "Lisbon team offsite", create it through `trips.service.create_trip` (Lisbon, Porto; 2030-06-10 → 2030-06-13; 3 travelers; budget `3000.00`).
- Then ensure `editor` (`editor` role) and `viewer` (`viewer` role) memberships exist, each independently, so an interrupted run converges on the next one. `outsider` gets nothing.
- Returns whether anything was created; running twice creates nothing the second time.

**Acceptance criteria (tests in `tests/test_seed.py`):**
1. After seeding: exactly one demo trip; members are organizer/organizer, editor/editor, viewer/viewer; outsider has no membership; one `trip_created` event.
2. Running the seed again creates no trip, membership, or event.
3. A run interrupted after the trip exists (simulated by deleting the editor membership) restores it.
4. README demo-users table/note lists each user's role on the demo trip.
5. `./task.sh check` passes.

**Dependencies:** TASK-1.3

---

### TASK-1.5 — Frontend bootstrap, compose wiring, and login

**Serves:** US-01 criterion 2 (an organizer can sign in to return to trips); `docs/architecture.md` §17a.

**Context for agent:**
Generate scaffolding with the CLI inside the `node-tools` container: `npm create vite@latest . -- --template react-ts` in `src/frontend` (do not hand-write Vite or tsconfig scaffolding). TypeScript strict (template default; keep it).

**What to build:**
- `src/frontend/` generated project, plus dependencies: `@tanstack/react-query`, `react-router`; dev: `vitest`, `jsdom`, `@testing-library/react`, `@testing-library/user-event`, `@testing-library/jest-dom`, `prettier`, `eslint-config-prettier`.
- `package.json` scripts: `dev`, `build` (`tsc -b && vite build`), `lint`, `format`, `format:check`, `test` (`vitest run`).
- `vite.config.ts`: dev-server proxy `/api` → `process.env.API_PROXY_TARGET ?? "http://localhost:8020"` with the `/api` prefix stripped; Vitest `jsdom` environment and setup file.
- `src/services/api.ts`: one `fetch` wrapper that adds `Authorization: Bearer`, parses the error shape into an `ApiError { status, code, message, fields: Record<string, string> }` (field keys = `details.fields[].field` without the `body.` prefix, first segment only, e.g. `destinations.0` → `destinations`), and calls an `onUnauthorized` callback on 401.
- `src/services/auth.ts`: `login`, `logout`, `me`.
- `src/constants.ts`: `ErrorCode`, `TripRole` `as const` objects.
- `src/hooks/useAuth.ts` (+ context provider): token in memory and `sessionStorage`; 401 clears it and routes to `/login`.
- `src/pages/LoginPage.tsx`; `src/App.tsx` with routes `/login` and a protected layout (header with user name and "Sign out"); minimal plain CSS.
- `docker-compose.yml`: `frontend` service (`node:22-alpine`, mounts `src/frontend`, `node_modules` volume, `npm install && npm run dev -- --host 0.0.0.0`), port `${FRONTEND_PORT:-5183}:5173`, `API_PROXY_TARGET=http://api:8000`, healthcheck (`wget -qO- http://localhost:5173`) with a start period, `depends_on: api (healthy)`.
- `.env.example`: `FRONTEND_PORT=5183`. Remove "frontend" from the compose header comment's not-yet-added list.

**Specifications:**
- HTTP only in `services/`; pages render hook state.
- Login errors show the backend message ("Invalid username or password.").
- `./task.sh check` now runs (does not skip) `npm run lint`, `format:check`, `build`, `test`.

**Acceptance criteria:**
1. Vitest: `api.test.ts` — error body parsed into `ApiError` with field map; 401 triggers `onUnauthorized`; bearer header sent when a token exists.
2. Vitest: `LoginPage.test.tsx` — successful login stores the token and navigates to `/trips`; a 401 shows the error message and stays on the page.
3. `./task.sh check` passes and its output shows the frontend steps running, not skipped.
4. `docker compose up -d --build --wait` brings `frontend` to healthy; `http://localhost:5183` serves the app; `/api/healthz` is proxied to the API.

**Dependencies:** TASK-1.3 (API contract); can run in parallel with TASK-1.4.

---

### TASK-1.6 — Trips UI: list, create form with field errors, detail

**Serves:** US-01 criteria 1, 2, 4.

**What to build:**
- `src/lib/money.ts`: `formatMoney(amount: string, currency: string)` that only formats the backend's decimal string for display (no float arithmetic), reused by every later price view; unit-tested.
- `src/services/trips.ts`: `listTrips`, `getTrip`, `createTrip` with `Trip` and `TripCreate` types matching `TripOut`/`TripCreate`.
- `src/hooks/useTrips.ts`: `useTrips`, `useTrip(id)`, `useCreateTrip` (TanStack Query; invalidates the list on success).
- `src/pages/TripsPage.tsx` (list with name, destinations, dates, role; empty state; link to create), `NewTripPage.tsx` (form: name, destinations as a dynamic list of inputs, dates, travelers, budget as text), `TripPage.tsx` (detail: all saved fields, `USD` budget as returned, role, version).
- Routes `/trips`, `/trips/new`, `/trips/:tripId`; `/` redirects to `/trips`.

**Specifications:**
- On 422 the form shows each `details.fields` message next to its field (unmapped fields in a form-level message) and does not navigate; nothing claims the trip was saved.
- On 201 navigate to the trip detail rendered from the server response.
- Budget is sent as the string the user typed; the UI displays `budget_amount` as returned, never computes it.
- Detail 404 shows "Trip not found" (the same for nonparticipants).
- Submit button disabled while the request is in flight (no double-create).

**Acceptance criteria (Vitest + Testing Library, `fetch` stubbed at the network boundary):**
1. `NewTripPage.test.tsx`: a 422 with `body.ends_on` and `body.destinations.0` errors shows both messages beside their fields and stays on the form; a 201 navigates to `/trips/{id}`.
2. `TripsPage.test.tsx`: renders trips with role; empty state when the list is empty.
3. `TripPage.test.tsx`: renders saved fields including `budget_amount` verbatim; 404 shows "Trip not found".
3a. App-level 401: starting signed in, a 401 from `GET /trips` clears the stored session and shows the sign-in page (carried over from the TASK-1.5 evaluation).
4. `./task.sh check` passes.

**Dependencies:** TASK-1.5
