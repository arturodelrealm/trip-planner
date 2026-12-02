# Plan 001 — US-01: Create and return to a trip

## Scope

**In:** the trip aggregate (trips, destinations, members, append-only events), `POST /trips`, `GET /trips`, `GET /trips/{trip_id}`, the shared `require_trip_role` dependency, an idempotent demo trip in the seed, and the frontend bootstrap with login, trip list, create-trip form, and trip detail.

**Out (deferred):**

- Editing a trip (`PATCH /trips/{id}` with `expected_version` and 409 `VERSION_CONFLICT`) — US-01 never edits a saved trip, so this belongs to US-06. `version` starts at 1 and the event log exists now so US-06 only adds the write path.
- Managing members (US-02). The seed creates editor and viewer memberships directly so roles are testable.
- SSE (`@microsoft/fetch-event-source` is not installed until an SSE story needs it), itinerary, search, bookings, documents, MCP.

## Sources

- `prd.md` — US-01 (and US-02 only for the role model it relies on)
- `docs/architecture.md` — §4 modules, §5 identity and authorization, §6 data model, §8 concurrent editing, §17 operations, §17a frontend, §19 limitations
- `openAPI.json` — `SearchRequest.travelers` (1–20) and `destination` (1–200 chars), so a saved trip can later be searched without reshaping
- `AGENTS.md`, `.claude/rules/` (backend, database, domain, constants, testing, frontend, simplicity, test-identities)

## Criterion → design map

| US-01 criterion | Design |
|---|---|
| 1. Destinations, dates, budget in USD | `trips` (name, starts_on, ends_on, travelers, budget_amount `NUMERIC(12,2)`, version, created_at) + `trip_destinations` (trip_id, position, name). Budget is USD by definition; responses carry `currency: "USD"`. |
| 2. Return in another session | Trips are owned through `trip_members` (creator = `organizer`). `GET /trips` lists the caller's trips with their role; `GET /trips/{id}` behind `require_trip_role(VIEWER)`. Data is keyed by user, not by login session. |
| 3. Survive a restart | Everything is in Postgres (named volume). Tested with a new app instance and engine; verified manually by restarting the compose stack. |
| 4. Actionable feedback | 422 `VALIDATION_ERROR` with `details.fields[{field, message}]` (existing handler shape) for every rule; nothing is written on failure; the create response is read back from the database after commit, so the UI only shows what was saved. |

## Decisions

- **`require_trip_role(min_role)`** lives in `app/trips/dependencies.py` (it needs `trip_members`, and `app.core` may not import feature modules). It is a dependency factory reading the `trip_id` path parameter. Nonparticipant or nonexistent trip → 404 `NOT_FOUND` (same body for both). Participant below `min_role` → 403 `FORBIDDEN` (new error code). Role lookup is a plain query (`queries.get_member_role`) so MCP tools can reuse it later.
- **`TripRole`** `StrEnum` (`viewer`, `editor`, `organizer`) with an explicit rank for `>=` comparison. **`TripEventKind`** `StrEnum` with `TRIP_CREATED = "trip_created"`.
- **Create in one transaction:** trip (version 1) + destinations + organizer membership + `trip_created` event (trip_version 1, actor = creator).
- **Validation split (no rule in two app places):**
  - *Pydantic (shape):* `extra="forbid"`; `name` stripped, 1–200 chars; `destinations` 1–20 items, each stripped, 1–200 chars (so blank is rejected); `starts_on`/`ends_on` ISO dates; `travelers` int 1–20; `budget_amount` `Decimal`, `ge=0`, `max_digits=12`, `decimal_places=2` (string or JSON number accepted, never converted to float).
  - *Service (business rule):* `ends_on >= starts_on`, raised as `AppError(VALIDATION_ERROR, 422, details={"fields": [{"field": "body.ends_on", ...}]})` — same shape as Pydantic errors. It is in the service because it is a cross-field domain rule that US-06's edit path will reuse.
  - *Database (backstop, not app logic):* check constraints `ends_on >= starts_on`, `travelers BETWEEN 1 AND 20`, `budget_amount >= 0`, role in enum values; unique `(trip_id, user_id)` and `(trip_id, position)`.
  - Not enforced (PRD is silent): dates in the past, duplicate destination names.
- **Money** is `Decimal` end to end and serialized as a string with two decimals (`"2500.00"`).
- **Reusable code lives in shared modules, not in the feature that first needs it.** Money handling is reused by itineraries, pricing, bookings, and documents, so it goes in `app/core/money.py` from the start: the `Currency` `StrEnum` (`USD`), the `MoneyNumeric` SQL type (`NUMERIC(12,2)`, `asdecimal=True`), and the `MoneyAmount` Pydantic type (`Decimal`, `max_digits=12`, `decimal_places=2`, serialized as a two-decimal string). Feature schemas add only their own bounds (for example `ge=0` on a budget). Price arithmetic (totals, `ROUND_HALF_UP` rounding) belongs in `app/planning/` when a story first needs it; nothing speculative is added now. On the frontend, money display formatting lives in `src/lib/money.ts`, and role ranking in `src/constants.ts`. Rules other modules will reuse (`TripRole` ranking, the trip date-range rule) are module-level functions in their owning module, imported rather than copied.
- **API surface:**
  - `POST /trips` (any authenticated user) → 201 `TripOut`.
  - `GET /trips` → 200 `list[TripOut]`, only the caller's trips, ordered by `starts_on`, then `name`.
  - `GET /trips/{trip_id}` → 200 `TripOut` (viewer+), 404 for nonparticipants and unknown ids, 422 for a malformed UUID.
  - All three → 401 `NOT_AUTHENTICATED` without a valid session.
  - `TripOut`: `id`, `name`, `destinations: list[str]` (by position), `starts_on`, `ends_on`, `travelers`, `budget_amount: str`, `currency: "USD"`, `version`, `role` (caller's), `created_at`. One schema for list and detail.
- **Seed:** demo trip "Lisbon team offsite" (Lisbon, Porto; 2030-06-10 → 2030-06-13; 3 travelers; 3000.00 USD), created through `trips.service.create_trip` as `organizer`; `editor` and `viewer` memberships ensured individually; `outsider` none. Re-running converges and creates nothing new. Destinations may be realigned with mock fixtures when the mock exists.
- **Frontend:** generated with `npm create vite@latest -- --template react-ts`; TanStack Query, React Router, Vitest + Testing Library + jsdom, ESLint (`typescript-eslint` flat config + `eslint-config-prettier`, TypeScript pinned to ~6.0) + Prettier, plain CSS. The SPA calls `/api/*`; the Vite dev server proxies to the API (`API_PROXY_TARGET`), so the backend needs no CORS. Compose runs the dev server as service `frontend` on `FRONTEND_PORT` (default 5183; host port 5173 is often taken by other Vite apps). Once `src/frontend/package.json` exists the task runner stops skipping frontend checks; no runner change is needed beyond verifying it.
- **Import-linter:** `app.core` forbidden from importing `app.trips`; new contract `app.trips.queries` may not import `app.trips.service` (keeps queries safe for MCP later).

## Assumptions

- PR #1 (login) is merged into `main`; the branch `feat/us-01-trips` starts from `main` at `1221cc0`.
- No open question remains that the docs do not settle.

## Epic outline

| Epic | Goal | Stories |
|------|------|---------|
| 1 | Trips end to end: schema, create, read with authorization, seed, frontend | US-01 |

## Cross-epic dependencies

```text
Epic 1 (single epic)
```

## Planner notes

- 2026-12-02: Initial plan for US-01. Trip editing and version conflicts deferred to US-06; membership management deferred to US-02.
- 2026-12-02: Operator asked that reusable functions, especially money handling, live in shared modules. Added `app/core/money.py` to TASK-1.1/1.2 and `src/lib/money.ts` to TASK-1.6.
- 2026-12-02: The queries→service import contract moved from TASK-1.1 to TASK-1.2: import-linter fails on a module that does not exist yet.
- 2026-12-02: The Vite template now generates TypeScript 7 + oxlint; typescript-eslint supports only TypeScript < 6.1. Operator chose to keep ESLint and pin TypeScript ~6.0. Frontend host port default moved to 5183 because 5173 is commonly taken on developer machines.
