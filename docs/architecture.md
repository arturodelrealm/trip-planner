# Architecture

Status: **draft** — the decision log (§20) lists what is decided and what is still open.

Related: [provider contract notes](provider-contract.md), [PRD](../prd.md), [candidate guide](../candidate-guide.md).

## 1. Goals and priorities

The product is a shared trip planner that talks to an unreliable external provider. The architecture optimizes, in order, for:

1. **Honest state.** Nothing is shown as saved, booked, or ready before it is. Estimates, confirmed prices, and uncertainty stay distinct.
2. **No lost or duplicated work.** Concurrent edits do not overwrite each other; retried bookings do not duplicate; interrupted jobs resume.
3. **One permission model** enforced on every entry point: REST, SSE, document downloads, and MCP tools.
4. **Small surface.** One backend codebase, one database, one worker process. No extra infrastructure unless a guarantee needs it.

## 2. Components

```mermaid
flowchart LR
  FE[Frontend SPA] -- REST --> API
  FE -- POST + SSE --> AS[assistant: FastAPI<br/>LLM tool loop, no database]
  subgraph Backend image
    API[api: FastAPI<br/>REST, /mcp internal]
    W[worker: job runner]
  end
  API <--> DB[(PostgreSQL)]
  W <--> DB
  W --> FS[(document volume)]
  API --> FS
  API -- HTTP, OpenAPI contract --> MOCK[provider-mock: FastAPI]
  W -- HTTP, OpenAPI contract --> MOCK
  MOCK <--> MDB[(provider_mock database)]
  AS -- MCP over streamable HTTP, user's token --> API
  AS -- OpenAI-compatible chat API --> LLM[(LLM provider)]
```

| Process | Responsibility |
|---|---|
| `api` | REST API and the MCP server at `/mcp`. Stateless; can run multiple replicas. |
| `assistant` | Separate service (`src/assistant`): the LLM tool loop, streamed to the UI over SSE. No database and no import of `app`: it reaches trip data only through `/mcp` with the signed-in user's token. Stateless. |
| `worker` | Same image, different entrypoint. Runs persisted jobs: booking submission, reconciliation, pending-booking polling, document generation. |
| `postgres` | All application state, including the job queue and the event log. |
| `provider-mock` | Independent service implementing `openAPI.json`. Own datastore. The application never imports its code or reads its data. |
| `frontend` | SPA served as static files (dev server locally). |

**Why a modular monolith + worker:** every guarantee we need (atomic writes, job durability, event ordering) comes from one Postgres transaction. Splitting services would add distributed consistency problems without satisfying any requirement better.

**`/mcp` is internal.** It is reachable only on the internal network used by the assistant; its port is not published. External MCP clients are not supported (the PRD does not require them). Even if it were exposed, every tool enforces the acting user's permissions and nothing writes, so it would grant no more than the UI.

## 3. Execution model: async, concurrency, background work

Three different concerns, three different mechanisms:

| Concern | Mechanism |
|---|---|
| Waiting on I/O (provider calls, SSE connections, MCP, LLM streaming) | `async` end to end: FastAPI, `httpx.AsyncClient`, SQLAlchemy `AsyncSession` + asyncpg |
| Correctness under simultaneous requests | The database: transactions, unique constraints, `SELECT … FOR UPDATE`, version columns |
| Work that must survive restarts (bookings, documents) | Persisted jobs run by the worker — never FastAPI `BackgroundTasks` or `asyncio.create_task` |

Async is an I/O choice, not a correctness guarantee. SQLAlchemy relationships use `lazy="raise"`; loading is explicit (`selectinload`), which also avoids hidden queries.

The worker runs **one job at a time**. When idle it polls the `jobs` table every `WORKER_POLL_INTERVAL_SECONDS` (1 s); after a job it claims the next one at once. More throughput means more `worker` replicas, which `SKIP LOCKED` makes safe. A run is three short transactions (§12): the claim (committed at once, so no row lock is held while the handler works), the handler's writes together with the job's completion, and, on failure, the retry or terminal-failure bookkeeping.

## 4. Backend modules

```
src/backend/app/
  core/        config (pydantic-settings), db session, auth, errors, logging, request ids
  trips/       trips, destinations, members, roles
  itinerary/   items, ordering, quote snapshot, optimistic version checks
  planning/    pure functions: itinerary issues (itinerary.py), pricing lines and budget totals (budget.py); no I/O
  provider/    the only HTTP client for the provider; generated contract models
  search/      search orchestration, short-lived result cache, freshness metadata
  bookings/    booking intents, state machine, submission/reconciliation handlers
  documents/   snapshot, rendering, storage, sweep
  jobs/        job table, claim/lease loop, retry policy (see below)
  events/      SSE status stream (planned, §13; the event log is written by trips today)
  mcp/         read-only MCP tools (call read queries only)
```

The assistant is not a backend module: it is its own service in `src/assistant` (§14).

Layering: `router → service → SQLAlchemy model`. No repository layer. Read-only functions live in `<module>/queries.py`; functions that write live in `<module>/service.py`. `planning/` holds the pure calculation code so it is unit-testable without a database.

`jobs/` contents:

| File | Holds |
|---|---|
| `constants.py` | `JobStatus` (`queued`, `running`, `succeeded`, `failed`) and `JobKind` (`submit_booking`, `check_booking`) |
| `models/job.py` | The `Job` model |
| `service.py` | `enqueue_job` and the handler-facing types: `ClaimedJob`, `Handler`, `Registration` |
| `registry.py` | `build_registry(settings, provider, clock)`: the one place that maps each kind to its handler |
| `worker.py` | Claim, fenced completion and failure, backoff, the loop (`run_worker`) and the process entrypoint (`python -m app.jobs.worker`) |

Feature modules import only `app.jobs.service` and `app.jobs.constants`: they enqueue and write handlers, while the worker process alone builds the registry and runs jobs.

### Extension points

External systems and interchangeable formats sit behind interfaces we own (`typing.Protocol`), with the implementation chosen from settings in one place and injected:

| Interface | Methods (sketch) | Implementations now | Later, without touching callers |
|---|---|---|---|
| `TravelProvider` | `search`, `get_offer` (snapshots an offer when it is added, reviewed, or booked), `create_booking`, `get_booking`, `get_booking_by_reference`, with our own types (`BookingRequest`, `ProviderBooking`) and exceptions; the fake and the HTTP client pass one contract suite | HTTP client for `openAPI.json` (`TRAVEL_PROVIDER=http`) | Another provider or contract version |
| `LLMClient` | `complete(messages, tools) -> reply` (reply = text and/or tool calls, in our types) | OpenAI-compatible chat client (`LLM_PROVIDER=openai_compatible`; Groq, OpenAI, the Hugging Face router, Gemini or Ollama by base URL); scripted fake for tests and evaluations | A vendor without an OpenAI-compatible API |
| `DocumentRenderer` | `format`, `media_type`, `extension`, `render(snapshot) -> bytes`; failures raise `DocumentRenderError` | HTML (`DOCUMENT_FORMAT=html`) | PDF, Markdown |

**Documents as a black box.** The rest of the system only builds a `DocumentSnapshot` (a Pydantic model: trip facts, the itinerary response with items, booking history, price basis, issues and budget totals, trip version, snapshot time) and hands it to the configured `DocumentRenderer`, which returns bytes and names its format, media type and extension. Storage, hashing, statuses, and downloads never look inside. Templates (Jinja2, autoescaped, `StrictUndefined`) live inside the HTML renderer, and amounts are formatted from `Decimal`, never through `float`. Renderers must be deterministic (no clock), so regenerating gives identical bytes. `build_document_renderer(settings)` in `app/documents/rendering.py` is the one place that maps `DOCUMENT_FORMAT` to a class: a new format is a new `DocumentFormat` value and a new renderer there; nothing else changes. Format, media type and storage key are stored on each document row, so changing the setting never breaks older downloads. `tests/test_document_contracts.py` runs the same suite over the HTML renderer and a plain-text test renderer.

**LLM as a black box.** The assistant owns the prompt, the MCP session, and the tool loop; `LLMClient` (`assistant/llm.py`) only turns messages and tool definitions into a reply, and maps the vendor's errors to our own (`LLMUnavailable`, `LLMRateLimited`, `LLMInvalidResponse`) instead of returning empty values. Vendor and model come from settings (`LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_API_KEY`), read in one place (`build_llm_client`). The implementation is an OpenAI-compatible chat client (`assistant/openai_compatible.py`, official `openai` SDK with a configurable base URL), so switching between hosted and free vendors is configuration; the model must support tool calling. `tests/test_llm_contract.py` runs one suite over that client (against a fake vendor) and the scripted fake.
| `DocumentStorage` | `write(key, bytes)` (atomic), `read(key) -> bytes` (raises `StoredFileMissing`) | Local filesystem (`DOCUMENT_STORAGE_DIR`, a volume shared by `api` and `worker`) | Object storage (S3) |
| `Clock` | `now()` | System clock | Controllable clock in tests |

Interfaces use our types; vendor SDK types and HTTP details stay inside the implementation. Every implementation passes the interface's contract tests. Only the implementations listed as "now" are built.

**Provider as a black box.** `app/provider/interface.py` holds the `TravelProvider` Protocol and everything that crosses it: `SearchQuery`, `Offer` (price as `Decimal`, aware datetimes), `SupplierWarning`, `SearchOutcome`, `BookingRequest`, `ProviderBooking`, and the exceptions `ProviderUnavailable(retry_after)`, `ProviderTimeout`, `ProviderBadRequest`, `ProviderNotFound`, `ProviderUnauthorized`, `ProviderRateLimited(retry_after)`, `ProviderOutcomeUnknown`, `ProviderOfferChanged` / `ProviderOfferUnavailable` and `ProviderBookingConflict` (with the provider's `code`), each carrying the provider's `request_id`. `app/provider/http.py` implements it with the models generated from `openAPI.json` (`app/provider/contract.py`, checked by a drift test). `app/provider/factory.py` is the one place that reads `TRAVEL_PROVIDER`, builds the implementation once per app (one shared `httpx.AsyncClient`, closed on shutdown), and serves it through the `get_travel_provider` dependency. Search code never sees a URL, status code, or contract model. `tests/test_travel_provider_contract.py` runs the same suite on the test fake and on the HTTP client against the real mock.

### Boundary enforcement

Enforced with `import-linter` in `make check`:

- Nothing under `app/` imports `provider_mock`.
- Only `app.provider` performs HTTP calls to the provider: no other module imports `httpx`, `app.provider.contract`, or `app.provider.http` directly (callers reach the implementation only through the factory).
- `app.core` imports no feature module, `app.provider` and `app.search` included.
- `app.mcp` may import `*.queries`, never `*.service` (wildcard `app.**.service`) or `app.provider.factory`.
- `app.core` imports no feature module (including `app.jobs`).
- Feature modules (`app.mcp` included) do not import `app.jobs.worker` or `app.jobs.registry`. The contract names its source packages, so a new feature package must be added to it.

## 5. Identity and authorization

- **Minimal login.** Seeded test users (organizer, editor, viewer, outsider) with demo passwords. `POST /auth/login` (username + password) returns an opaque session token: random, stored hashed in `sessions` with an expiry, sent as `Authorization: Bearer`. `POST /auth/logout` revokes it. `POST /auth/register` (username + password of at least 8 characters) creates a user, with the username as display name, and signs them in; a taken username, compared case-insensitively, is 409 `USERNAME_TAKEN`, and the unique constraint settles concurrent registrations. A new user belongs to no trip until they create one or an organizer adds them. Passwords are hashed with a standard library (Argon2). No email, password reset, or invitations; trip membership is managed by organizers among existing users.
- `trip_members(trip_id, user_id, role)` with `viewer < editor < organizer`. Higher roles inherit lower ones.
- **Participant** = any member of the trip, whatever the role. **Nonparticipant** = any authenticated user without a `trip_members` row for that trip, even if they belong to other trips.
- A single dependency, `require_trip_role(min_role)` in `app/trips/dependencies.py` (it reads the `trip_id` path parameter), is used by REST routes, the SSE endpoint, document downloads, and every MCP tool. Its role lookup is the plain query `trips.queries.get_member_role`, which MCP tools reuse without FastAPI.
- Nonparticipants get **404**, not 403, so trip ids do not leak existence: an unknown trip and a trip the caller is not a member of produce the same `trip_not_found()` body from the same single query. A member below the required role gets **403** `FORBIDDEN` (members already know the trip exists).
- Creating a trip (`POST /trips`) needs only a session; the creator becomes its `organizer` in the same transaction.
- The assistant calls `/mcp` with the **acting user's** token; a trip id alone grants nothing.

### Membership (US-02)

- The organizer adds an existing user by **username**, normalized the same way as at login, and grants `viewer` or `editor`. There is no user directory: the organizer must know the username. An unknown username is a 422 on `body.username`, so an organizer can learn whether a username exists.
- `organizer` cannot be granted, and the organizer's own membership cannot be changed or removed (409 `ORGANIZER_MEMBERSHIP_LOCKED`). Each trip therefore keeps exactly its creator as organizer, and no request can leave it without one.
- The organizer switches members between `viewer` and `editor` and removes members. Removal deletes the `trip_members` row; the `member_removed` event keeps the history. Because `require_trip_role` reads the role from the database on every request (it is never cached in the session or token), a removed or demoted member is refused on their next request.
- Every membership change is a versioned trip write (§8): it sends `expected_version`, bumps the trip version and writes one `trip_events` row in the same transaction. Writes return the member list as read back after commit, with the new `trip_version`.
- Errors: 409 `ALREADY_MEMBER` (the user is already on the trip, including the organizer adding themself), 404 `MEMBER_NOT_FOUND` (the target user is not a member), 409 `ORGANIZER_MEMBERSHIP_LOCKED`, 409 `VERSION_CONFLICT`. Concurrent adds of the same user give one 201 and one `ALREADY_MEMBER`: the membership is inserted before the version bump, so the second insert waits on the unique index.

### Permission matrix

Built routes, as covered route by route in `tests/test_trip_permissions.py`. That test fails when a trip-scoped route has no row there. Every row below goes through `require_trip_role`; without a session every route returns 401.

| Route | Viewer | Editor | Organizer | Nonparticipant |
|---|---|---|---|---|
| `GET /trips/{id}` | 200 | 200 | 200 | 404 |
| `GET /trips/{id}/members` | 200 | 200 | 200 | 404 |
| `POST /trips/{id}/members` | 403 | 403 | 201 | 404 |
| `PATCH /trips/{id}/members/{user_id}` | 403 | 403 | 200 | 404 |
| `DELETE /trips/{id}/members/{user_id}` | 403 | 403 | 200 | 404 |
| `POST /trips/{id}/search` | 200 | 200 | 200 | 404 |
| `GET /trips/{id}/items` | 200 | 200 | 200 | 404 |
| `POST /trips/{id}/items` | 403 | 201 | 201 | 404 |
| `DELETE /trips/{id}/items/{item_id}` | 403 | 200 | 200 | 404 |
| `POST /trips/{id}/items/{item_id}/booking-review` | 403 | 200 | 200 | 404 |
| `POST /trips/{id}/bookings` | 403 | 202 | 202 | 404 |
| `GET /trips/{id}/bookings` | 200 | 200 | 200 | 404 |
| `GET /trips/{id}/bookings/{booking_id}` | 200 | 200 | 200 | 404 |
| `POST /trips/{id}/bookings/{booking_id}/check` | 403 | 202 | 202 | 404 |
| `POST /trips/{id}/documents` | 403 | 202 | 202 | 404 |
| `GET /trips/{id}/documents` | 200 | 200 | 200 | 404 |
| `GET /trips/{id}/documents/{document_id}` | 200 | 200 | 200 | 404 |
| `GET /trips/{id}/documents/{document_id}/file` | 200 | 200 | 200 | 404 |
| `POST /trips/{id}/documents/{document_id}/retry` | 403 | 202 | 202 | 404 |

MCP tools are covered per role in `tests/test_mcp_tools.py`: every trip-scoped tool succeeds for viewer, editor and organizer; a nonparticipant gets the same "Trip not found." tool error as an unknown trip id; without a valid session `/mcp/` answers 401 `NOT_AUTHENTICATED` before any MCP message is handled, `tools/list` included.

Planned entry points, not built yet. Each must authorize through `require_trip_role` with the role shown, and its own story adds a row to the matrix test (or, for MCP tools, an equivalent per-role test):

| Entry point | Minimum role | Story |
|---|---|---|
| Trip detail edits | editor | US-06 |
| SSE `GET /trips/{id}/events` | viewer, re-checked while the stream is open (§13) | the SSE story |

## 6. Data model

All money is `NUMERIC(12,2)` mapped to `Decimal`, using the shared types in `app/core/money.py` (`MoneyNumeric` for columns, `MoneyAmount` for Pydantic, serialized as a two-decimal string; `Currency.USD`). All timestamps are `timestamptz`. UUID primary keys. Schema changes go through Alembic.

| Table | Key columns | Notes |
|---|---|---|
| `users` | id, username (unique), display_name, password_hash | Seeded test users |
| `sessions` | id, user_id, token_hash (unique), expires_at, revoked_at | Opaque login sessions |
| `trips` | id, name, starts_on, ends_on, travelers, budget_amount, **version**, created_at | Aggregate root; `version` starts at 1 and guards all trip and itinerary edits. Check constraints: `ends_on >= starts_on`, travelers 1–20 (the provider's search bounds), budget ≥ 0 |
| `trip_destinations` | trip_id, position, name | One or more, ordered by position; unique (trip_id, position) |
| `trip_members` | trip_id, user_id, role | Unique (trip_id, user_id). Deleted when a member is removed; the event log keeps the history |
| `itinerary_items` | id, trip_id, offer_id, category, quote_snapshot (jsonb), quoted_price, quote_revision, valid_until, starts_at, ends_at, quoted_at | The last quote the group saw; never treated as confirmed. `quote_snapshot` is the provider's offer as received, keeping the schedule's local offsets that the `timestamptz` columns drop. Unique `(trip_id, offer_id)`: an offer is selected at most once. No stored position: items are always listed in schedule order (`starts_at`, then `ends_at`, as instants), served by an index on `(trip_id, starts_at)`. Hard-deleted on removal; the `item_removed` event keeps what it was. A removed item's bookings stay, with `itinerary_item_id` set null |
| `trip_events` | id (bigint identity), trip_id, trip_version, kind, actor_id (null for worker events), payload, created_at | Append-only log; feeds SSE and conflict explanations. Kinds: `trip_created` (written with the trip at version 1), `trip_updated` (payload: `changes`, each changed field with its `from` and `to`), `member_added`, `member_role_changed` (payload includes `previous_role`), `member_removed`, `item_added` and `item_removed` (payload: item_id, offer_id, title, category, price), `booking_requested` (payload: booking_id, item_id, offer_id, title, price) and `booking_status_changed` (payload: booking_id, item_id, from, to; no actor). Booking events are written at the trip's current version without bumping it (§10), so "events since version V" does not include booking events written at V |
| `bookings` | id, trip_id, itinerary_item_id (nullable, `ON DELETE SET NULL`), intent_id, offer_id, client_reference (unique), idempotency_key (unique), accepted_offer (jsonb), accepted_price, accepted_revision, status, provider_booking_id, failure_code, failure_message, last_provider_request_id, correlation_id, next_check_at, created_at, updated_at | Never deleted. Unique `(trip_id, intent_id)`. A partial unique index on `itinerary_item_id WHERE status IN (submitting, unknown, pending, confirmed)` allows one active booking per item. `status` has a check constraint. `accepted_*` are written once, from the offer fetched at request time, and never updated. `next_check_at` is when the next automatic step runs; null means none is scheduled, which is when "check again" is offered. An item's current booking is its latest by `created_at` |
| `documents` | id, trip_id, trip_version, last_event_id, snapshot (jsonb), snapshot_at, status, format, media_type, storage_key, sha256, size_bytes, failure_code, failure_message, actor_id, correlation_id, created_at, updated_at | Never deleted; the snapshot is written once. `status` has a check constraint. File fields are set when the document turns `ready`. Index `(trip_id, created_at)` |
| `jobs` | id, kind, payload (jsonb, default `{}`), status, attempts (default 0), run_at, locked_until, last_error, correlation_id, created_at, updated_at, finished_at | Postgres-backed queue (§12). `status` has a check constraint; `kind` is a plain `varchar(64)` without one, so a worker that meets a kind it has no handler for (for example during a rolling deploy) records the job as `failed` instead of the insert being rejected, and a new kind needs no migration. Payloads hold ids only. Index `(status, run_at)` serves the claim. No foreign keys: payloads point into other modules and the queue stays generic. Rows are kept after they finish |
| `search_cache` | request_hash, response (jsonb), searched_at, expires_at | Short TTL; never used for booking |

## 7. Option lifecycle

```
Search result  ──add──▶  Itinerary item  ──book──▶  Booking
(ephemeral)              (persisted, shared)        (intent + provider outcome)
```

1. **Search result.** Ephemeral: compared and discarded freely; not stored as trip data (only in the short search cache). Any participant can search.
2. **Itinerary item** (editor+). Adding an option means selecting it for the plan (the PRD minimum): it counts in totals and conflict checks and can be booked. Stores the stable `offerId` and a **quote snapshot** (price, revision, `validUntil`, schedule, restrictions, `quoted_at`). Always shown as an estimate with its age, and as an expired estimate after `validUntil`.
   - **Adding (US-04).** `POST /trips/{id}/items` takes only `{offer_id, expected_version}`. The server releases its database connection, calls `TravelProvider.get_offer`, and stores the answer as the snapshot, so a client can never set a price or schedule. An unavailable offer is refused (409 `OFFER_UNAVAILABLE`); a changed price is stored as quoted, and the UI says "price updated from X to Y" (it is still an estimate, and booking re-checks). An unknown offer is 404 `OFFER_NOT_FOUND`; any other provider failure is 503 `PROVIDER_UNAVAILABLE` with `provider_request_id` and `Retry-After` when known, nothing saved, no automatic retry. A second add of the same offer is 409 `ITEM_ALREADY_IN_ITINERARY`. New items go last.
   - **Order** follows the schedule: items are listed by start, then end, compared as instants, so a plan always reads chronologically and there is nothing to arrange by hand. **Remove** is `DELETE /trips/{id}/items/{item_id}?expected_version=`. Every write answers with the whole itinerary as read back after commit (`trip_version`, items with their line `price`, issues, `budget`).
   - **Refresh quote** (not built; deferred): would call `GET /offers/{offerId}`, replace the snapshot, and bump the trip version. Booking review fetches live terms anyway.
   - **Removal is blocked** while the item has a booking in `submitting`, `unknown`, `pending`, or `confirmed` (409 `ITEM_HAS_ACTIVE_BOOKING`). Cancellation is out of scope, so removing it would hide a booking that still exists at the provider. Items whose bookings are all `failed` or `rejected` can be removed; those booking rows remain as history.
3. **Booking.** Exists only after an editor requests it for an itinerary item and confirms the **current** terms (section 10).

Quotes last minutes; group decisions take longer. The design therefore never assumes an offer is unchanged — booking always re-checks live. Candidate lists (`proposed` vs `planned`) and voting are possible extensions, not built: neither is required by the PRD.

## 8. Concurrent editing (US-06)

- Every itinerary or trip mutation sends `expected_version`.
- In one transaction: `UPDATE trips SET version = version + 1 WHERE id = :id AND version = :expected`; if zero rows → **409 `VERSION_CONFLICT`** with the current trip and the `trip_events` since the client's version ("Ana removed the hotel at v12").
- The change, the version bump, and the `trip_events` row commit together. The client knows its change was saved only when it receives the new version.
- `trips.service.record_trip_change` implements the check, the bump and the event, and every trip write reuses it (membership, itinerary, trip details). It runs **before** the write touches any other row a concurrent writer could change, so writers queue on the trip row and the loser gets a 409 instead of an error from a row the winner already changed.
- **The 409 explains itself.** `details` = `{current_version, events, events_truncated}`. `events` come from `trips.queries.events_since`: every event with `trip_version` greater than the client's, oldest first, each with `trip_version`, `kind`, `actor` (display name, null for the worker), `payload`, and `created_at`, capped at the 50 most recent (`events_truncated` says when older ones were left out). The query runs in the losing transaction after its version update waited for the winner, so under READ COMMITTED it sees the winner's event. No trip snapshot is included: the client refetches the trip anyway. Authorization runs before the write, so a nonparticipant gets 404 and never sees events.
- **Editing trip details** is `PUT /trips/{id}` (organizer), replacing name, destinations, dates, travelers, and budget with `expected_version`. It locks the trip row, compares the stored values with the request, and records only the changed fields in `trip_updated`. Dates and travelers that no longer match selected offers show up as itinerary issues; nothing is changed in the itinerary.
- **UI.** A refused write says "Not saved", lists the changes in plain language ("v12: Ana removed “Hotel Sol”"), and the trip queries reload. The user's input stays (form values, the item or member they acted on). A **Reapply my change** button sends the same change again with the reloaded version; it is enabled once the reload has reached the conflict's `current_version` and is hidden when the change no longer applies (the item or member is gone). Nothing is retried automatically, because that could override a decision someone else just made.
- Coarse granularity (one version per trip) is a deliberate simplification: more conflicts, but no partial merges that could break consistency. Resolution is "reload, review what changed, reapply".

## 8a. Validation (US-01)

- **Shape** lives in Pydantic request schemas (`extra="forbid"`, required fields, lengths, travelers 1–20, money with at most two decimals and 12 digits). **Business rules** live in services as module-level functions that every write reuses (for example `trips.service.check_date_range`). The database adds check constraints as a backstop, not as the source of truth.
- Every failure is a 422 `VALIDATION_ERROR` with `details.fields[{field, message}]`, whichever layer raised it, and nothing is written. Write endpoints respond with the row as read back after commit, so a client only sees what was stored.
- The frontend submits values as entered (`noValidate`) and shows the backend's messages next to each field; it does not duplicate the rules.

## 9. Search, freshness, and calculations (US-03, US-04, US-05)

### Search

- `POST /trips/{id}/search` (viewer and above) searches **one category** per request. `destination` is optional and defaults to every trip destination; `starts_on`, `ends_on`, and `travelers` default to the trip's and may be overridden (shape checks only: `starts_on <= ends_on`, 1–20 travelers). `search.queries.search_trip` makes one provider call per destination, concurrently, and releases its database connection before waiting on the provider. Search is a read: results are never stored as trip data.
- **Origin.** The contract requires an origin for transport and trips have none, so the request carries an optional `origin`: required for `transport` (422 on `body.origin`), ignored otherwise. Nothing about it is stored.
- **One result group per destination**, each with its own `status`: `complete`, `partial` (offers plus one warning per failed supplier), `empty`, or `failed` (provider unavailable, rate limited with `retry_after` when given, timeout, or an unusable answer, with `error_message` and `provider_request_id`). The endpoint answers 200 even when every group failed: a failure is data, so one destination failing never hides another's offers.
- Every successful group carries `searched_at` (the provider's search time), each offer `valid_until`; the UI labels offers as estimates and marks those past `valid_until` as expired. API fields are snake_case like the rest of the API.
- **No automatic retry** on 429/503 during search: the user sees `failed` with `retry_after` and retries; retrying in the request would hide the state the user needs to see.
- **Cache.** Successful provider answers (complete, partial, empty) are kept for `SEARCH_CACHE_TTL_SECONDS` (60) in the API process, keyed by the normalized query (category, case-folded destination and origin, dates, travelers), never by trip or user. A cached group says `cached: true` and keeps the original `searched_at`, so its age is visible. Failures are never cached. The store is a bounded `cachetools.LRUCache`; expiry is measured with the injected `Clock`. Booking review will always fetch `GET /offers/{id}` live.

### Calculations (`planning/`, pure functions)

- **Pricing lines** (`planning.budget.pricing_line`). One line per itinerary item; its basis and amount come from the same function, so they cannot disagree. The basis is decided by the item's current booking: `confirmed`, `pending` (also for `submitting`) and `unknown` count the booking's **accepted price**; `estimate` (no booking, or the current one `failed` or `rejected`) and `expired_estimate` (quote past `validUntil`) count the **last quote**. The itinerary exposes the amount as each item's `price`; `offer.price` stays the last quote. A confirmed price therefore never moves when the provider's price changes later, and the UI shows "Booked at X (last quote Y)" when the two differ.
- **Totals** (`planning.budget.budget_totals`, exposed as the itinerary's `budget`). One subtotal per basis (`confirmed`, `pending`, `unknown`, `estimate`, `expired_estimate`), `outstanding_estimates` = estimate + expired estimate, `projected_total` = every line (pending and unknown count because the charge may exist), `budget_remaining` = budget − projected, negative when over. Offer prices are already totals for the party and the whole stay or segment; nothing is multiplied by nights or travelers. Booking transitions do not bump `trip_version`, and the UI's itinerary polling during bookings refreshes the totals.
- **Rounding.** Provider amounts have exactly two decimals, so every subtotal and total is an exact `Decimal` sum. The only derived value, `projected_per_traveler` = projected ÷ travelers, is rounded `ROUND_HALF_UP` to cents, shown as "about X per traveler (display only)", and never summed or fed into another value.
- **Itinerary issues** (`planning.itinerary.itinerary_issues`, built in US-04; `now` comes from the injected clock). Each issue has a `code`, a `message`, `item_ids`, and `dates`:
  - `EXPIRED_QUOTE`: `valid_until <= now`.
  - `OFFER_UNAVAILABLE`: unavailable at the last quote.
  - `SCHEDULE_OVERLAP`: half-open intervals compared as instants, so back-to-back items never conflict. Transport and activities conflict with each other; stays conflict with stays; a stay never conflicts with transport or an activity. No travel-time buffers.
  - `OUTSIDE_TRIP_DATES`: the item's local start or end date (at its own offset) falls outside the trip dates.
  - `TRAVELERS_MISMATCH`: quoted for a different party size than the trip's.
  - `NIGHTS_WITHOUT_ACCOMMODATION` (the "missing information" check): trip nights, from `starts_on` to the night before `ends_on`, that no stay covers; a stay covers its local check-in date up to, not including, its check-out date.
  - `BUDGET_EXCEEDED`: `projected_total > budget_amount` (strictly; equal is within budget). One issue, with no items or dates, whose message states the projected total, the budget and the overrun. Built in `planning.budget.budget_exceeded` and appended by `itinerary.queries.get_itinerary`.
  - The UI and README explain these simplified rules.

## 10. Bookings (US-07, US-08)

### Local states

| State | Meaning | Shown as |
|---|---|---|
| `submitting` | Intent saved; provider has not accepted it yet (or returned 429/503, which never create bookings) | In progress |
| `unknown` | The request may have reached the provider; outcome not known (timeout, dropped connection, unexpected 5xx) | Unresolved — being checked |
| `pending` | Provider accepted; outcome pending | Pending at provider |
| `confirmed` | Provider confirmed | Booked |
| `failed` | Provider accepted, then failed | Booking failed |
| `rejected` | Provider definitively did not create it (`OFFER_CHANGED`, `OFFER_UNAVAILABLE`, 400) | Not booked — review new terms |

`rejected` (the request failed) and `unknown` (the outcome is unresolved) are separate, as US-08 requires. Terminal states: `confirmed`, `failed`, `rejected`.

### Flow

1. **Review.** `POST /trips/{id}/items/{item}/booking-review` (editor+) releases its database connection, fetches `GET /offers/{offerId}` live, and returns three things: the current offer, the item's quote, and a list of `changes` (price, revision, availability, schedule compared as instants). `requires_acceptance` is true when anything changed. `can_book` is false when the offer is unavailable or the item already has an active booking. The review writes nothing. The UI shows each change ("Price changed from X to Y") and books only when the user clicks "Book at USD Y" with the reviewed price and revision.
2. **Request.** `POST /trips/{id}/bookings` (editor+) with `{intent_id, item_id, offer_id, revision, price}`. The client generates `intent_id` once per click on "Book", so a resent request cannot book twice.
   - **Repeated or conflicting requests.**
     - A known intent in this trip with the same body returns **200** with the existing booking.
     - A known intent with a different body returns **409 `BOOKING_INTENT_CONFLICT`**.
     - Another intent while the item has an active booking returns **409 `ITEM_HAS_ACTIVE_BOOKING`**.
     - A mismatched `offer_id` returns 422.
   - **Current terms.** The server releases its connection and re-fetches `GET /offers/{offerId}`.
     - The revision and price must equal what the client accepted. Otherwise the answer is **409 `OFFER_CHANGED`**, with the current terms in `details.current`.
     - An unavailable offer returns **409 `OFFER_UNAVAILABLE`**.
     - A provider failure returns 503, and nothing is saved.
     - The app does not check `valid_until` against its own clock: the provider decides when it books.
   - **Saving the intent.**
     - The server locks the item row. This serializes the request with a removal of the item and with a concurrent request for it.
     - It re-checks the intent and the active booking.
     - In **one transaction** it inserts three rows:
       - the booking: `submitting`, a new `client_reference` and `idempotency_key`, and the fetched offer as the immutable accepted snapshot;
       - a `submit_booking {booking_id, step: 0}` job carrying the request's `correlation_id`;
       - a `booking_requested` event.
     - **The intent is saved before `POST /bookings` is ever called**: only the job calls it.
     - The request returns **202**.
     - A concurrent duplicate that gets past these checks hits a unique index and is answered like a repeated request.
3. **Submit (worker, `submit_booking`).** The job skips the booking unless it is still `submitting`. It sends `POST /bookings` with the **stored** key and a body built only from stored columns, then maps the answer:
   - 201/200 → adopt `pending`/`confirmed`/`failed`; `pending` schedules the first check.
   - 409 `OFFER_CHANGED` / `OFFER_UNAVAILABLE`, 400, 404 → `rejected` with `failure_code`.
   - 429/503 → stay `submitting`; a follow-up `submit_booking {step + 1}` runs at `now + max(Retry-After, backoff(step))` with the same key. Running out of steps makes the booking `unknown`, never `failed`, because an earlier run lost to a crash may have reached the provider.
   - timeout, connection error, other 5xx, an unreadable success → `unknown`, schedule a check.
   - 409 `IDEMPOTENCY_CONFLICT` / `REFERENCE_CONFLICT` → should not happen; `unknown`, then a check by reference.
   - 401 and unexpected errors are raised into the queue's own retries; the booking is untouched.
4. **Check (worker, `check_booking`).** The job skips the booking unless it is `unknown` or `pending`.
   - **Lookup.**
     - With a provider booking id, it calls `GET /bookings/{id}`.
     - Without one, it calls `GET /bookings/by-reference/{ref}`. A reference is the right key here: `clientReference` is unique for the dataset's lifetime, while idempotency keys are only guaranteed for seven days.
   - **A booking body** → adopt its status.
   - **By-reference 404** → replay `POST /bookings` with the **same key and body**.
     - The provider resolves the key before checking terms. It therefore returns an earlier accepted booking, or creates the booking now.
     - On replay, a 409 `OFFER_CHANGED` / `OFFER_UNAVAILABLE`, a 400 or a 404 proves no booking exists for that key → `rejected`.
   - **No usable answer** proves nothing, and the status is kept. That covers a timeout, 429/503, an unknown outcome, a conflict, and a 404 from `GET /bookings/{id}`.
   - While the result is `unknown` or `pending`, the next check runs at `now + max(Retry-After, backoff(step + 1))`.
5. **Steps and exhaustion.**
   - Each job run does one step, then enqueues the next step in the same transaction as the booking update. `Retry-After` is therefore honored exactly, and a booking has at most one follow-up job.
   - Backoff is deterministic: `min(BOOKING_POLL_MAX_SECONDS, BOOKING_POLL_BASE_SECONDS × 2^step)`, which is 5 s doubling, capped at 300 s.
   - After `BOOKING_MAX_CHECKS` (8) steps nothing more is scheduled. The booking **keeps its status**, with `next_check_at` null. It is never converted to `failed` without evidence.
6. **Check again.** `POST /trips/{id}/bookings/{booking_id}/check` (editor+) works for an unresolved booking (`submitting`, `unknown` or `pending`) that no submit or check job is queued or running for. That covers checks that ran out, and a chain the queue gave up on (repeated crashes, a 401, a long database outage).
   - It sets `next_check_at` and enqueues `check_booking {step: 0}` in one transaction, and returns 202.
   - A `submitting` booking becomes `unknown` first: its submission may have reached the provider, so only a check can tell.
   - In any other case it returns 409 `BOOKING_CHECK_NOT_ALLOWED`.
   - The UI offers the button when nothing is scheduled, or when the scheduled step is more than 10 minutes overdue, and stops polling then. The server's job lookup is what decides.

**State changes are guarded twice.**

- Handlers load the booking, release the connection, and call the provider. They then lock the booking row and apply the result only if the status is still the one they started from. A stale or duplicate run changes nothing and is logged as `booking_transition_ignored`.
- The new status comes from one pure function, `bookings.transitions.next_status`. It never leaves a terminal state and never sends `pending` back to `unknown`. It moves `unknown` only on provider evidence.
- Handlers never write `accepted_*`.
- Each status change writes a `booking_status_changed` event with no actor.

**Outside the version guard.** Booking requests take no `expected_version`, and bookings never bump the trip version. A booking is not an itinerary edit, and status changes by the worker would otherwise turn every editor's next edit into a 409. The item row lock and the unique indexes give bookings their own concurrency control.

**Reads.**

- `GET /trips/{id}/bookings` lists every attempt, newest first, including those whose item was removed (`item_id: null`).
- `GET /trips/{id}/bookings/{booking_id}` reads one booking.
- Each itinerary item embeds its bookings, newest first; the first is the current one.
- The UI refreshes the itinerary every 3 s while a current booking is `submitting`, or `pending`/`unknown` with a check scheduled, and stops otherwise. No SSE is needed.

A new attempt after `rejected` or `failed` is a new intent with a new key and reference; earlier records stay visible. Partial results across items (one confirmed, one failed) are shown per item, with next steps.

**Provider durability.** Per the contract, accepted bookings survive transport failures and provider restarts, terminal outcomes never reverse, and snapshots are immutable. The only way the provider "forgets" a booking is a deliberate mock fixture reset; the application then keeps its own record and shows reconciliation as unresolved (a documented limitation).

## 11. Documents (US-09, US-10)

### Fidelity to a point in time

- `POST /trips/{id}/documents` (editor+) locks the trip row, then snapshots the trip, every itinerary item with its booking history and price basis, the issues, and the budget totals as of now, in the same transaction that creates the `documents` row (`queued`) and its `generate_document` job. It answers 202 with the document; nothing is rendered in the request.
- **Deduplication.** Booking events do not bump the trip version, so a document records both `trip_version` and `last_event_id` (the newest `trip_events.id`). A request for the same `(trip_version, last_event_id)` returns the existing non-failed document with 200 instead of creating another. The trip row lock serializes concurrent requests, so several clicks create one document. Documents write no trip events, so they never make themselves outdated.
- The worker renders from the **snapshot**, never from live data. Later edits therefore cannot change an existing document; a newer state produces a **new** document with a new id.
- The document states the trip id, trip version and snapshot time. Booking statuses and prices are as of that moment (a booking pending at snapshot time stays "pending" in that document), and so is the estimate/expired-estimate split.
- The list (`GET /trips/{id}/documents`, newest first) marks a document **outdated** when its `trip_version` or `last_event_id` is behind the trip's; older documents remain downloadable as history.

### Status and failures

- Stored statuses: `queued`, `ready`, `failed`. The API reports **`generating`** for a `queued` document whose job is `running`: the handler cannot commit a status before its job completes (fenced completion, §12), and the job row is the truthful sign that a worker holds a live lease.
- Document jobs have `DOCUMENT_MAX_ATTEMPTS = 3`. Earlier failed attempts raise, so the queue retries them with backoff; on the last attempt the handler records the document `failed` (`RENDER_FAILED`, with the error) instead of raising, so a document never waits forever.
- `POST /trips/{id}/documents/{document_id}/retry` (editor+) re-queues the same snapshot when the document is not `ready` and has no queued or running job: it failed, or the queue gave up on its job without running the handler. Otherwise 409 `DOCUMENT_RETRY_NOT_ALLOWED`.
- The UI polls the list every 2 s while a document is `queued` or `generating`, and stops otherwise. Everything lives in the database, so a reload restores the same state.

### Storage integrity (row ↔ file)

- The handler renders, then `DocumentStorage.write` does temp file in the same directory → fsync → atomic rename to `{id}.{ext}` → fsync of the directory. Only then, in the transaction that completes the job, are sha256, size, format and media type recorded and the row set `ready`. A crash before that commit leaves the document `queued`; the job reruns after its lease and writes the same bytes (rendering is deterministic). A failed write removes its temporary file and leaves any previous file intact.
- Download (`GET …/{document_id}/file`, viewer+) serves only `ready` documents, after checking that the file exists and its size and sha256 match the row. If not, the row is marked `failed` (`FILE_MISSING` or `HASH_MISMATCH`) and the request answers 409 `DOCUMENT_NOT_READY`; the file is never served. Downloads are sent as attachments with `Cache-Control: private, no-store`.
- The snapshot lives in the database, so a failed or missing file is regenerated by retry with identical content.

## 12. Jobs

**A minimal table of our own, not a queue library.** We need enqueueing inside the caller's SQLAlchemy `AsyncSession` transaction on asyncpg. procrastinate (3.12) is the closest library, but its core depends on psycopg 3, with optional connectors for aiopg, psycopg2 and a synchronous SQLAlchemy setup, and none for asyncpg. Enqueueing atomically with our state change would therefore need a second driver and a second connection. The whole module is about 400 lines and gives exactly the guarantees documented below.

**Enqueue (transactional outbox).** `enqueue_job(session, kind, payload, *, clock, run_at=None, correlation_id=None)` adds a `queued` row to the caller's session and flushes; it never commits. The job commits or rolls back with the state change that needs it: never a booking without its job, or a job without its booking. The row stores the current `correlation_id` (§17).

**Claim.** One statement in its own transaction, committed at once:
`UPDATE jobs SET status = running, locked_until = now + lease, attempts = attempts + 1 WHERE id = (SELECT id … WHERE (status = queued AND run_at <= now) OR (status = running AND locked_until < now) ORDER BY run_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING …`.
Concurrent workers skip each other's rows instead of waiting, and no lock is held while the handler runs. The lease (`JOB_LEASE_SECONDS`, 300 s) is fixed, with no heartbeat: a crashed worker's job becomes claimable again once `locked_until` passes. `now` comes from the app `Clock`, not SQL `now()`, so tests control time.

**Attempts are counted at claim.** A job that kills the worker on every run still uses up its attempts: when a claim returns an attempt above the kind's maximum, the job is marked `failed` ("attempts exhausted") without running.

**Fenced completion, atomic with the handler's writes.** The handler gets a session and a `ClaimedJob` (`id`, `kind`, `payload`, `attempt`, `correlation_id`), writes, and does not commit. In the same transaction the worker runs `UPDATE jobs SET status = succeeded … WHERE id = :id AND status = running AND attempts = :claimed_attempt`. If a row comes back, the handler's writes and the completion commit together; if not, the lease was lost to another claim, everything rolls back, and `job_lease_lost` is logged. The claimed `attempts` value is the fencing token, so a stale run can never complete, fail, or reschedule a job a newer claim owns.

**Idempotency.** Database effects land with the completion or not at all. External effects (a provider call, a file write) can happen and then be followed by a crash or a lost lease, so handlers must be idempotent: booking handlers through the provider's idempotency key, document handlers through the atomic-rename protocol. Handlers load what they need, call out, then write, which keeps transactions short; a follow-up job is enqueued with `enqueue_job` in the handler's session so it commits with the completion.

**Failures and retries.**

- Each handler runs under `asyncio.timeout(JOB_HANDLER_TIMEOUT_SECONDS)` (240 s), which settings validation keeps strictly below the lease, so a healthy worker never runs past its lease. A timeout is a failed attempt like any exception.
- On an exception the handler's writes roll back, and a fresh, equally fenced transaction records `last_error` (`Type: message`, at most 2000 characters).
- While `attempt < max_attempts` the job returns to `queued` with `run_at = now + backoff`. Backoff uses equal jitter: `min(JOB_BACKOFF_MAX_SECONDS, JOB_BACKOFF_BASE_SECONDS × 2^(attempt−1)) × uniform(0.5, 1.0)` (base 2 s, cap 300 s). It is a one-line function rather than tenacity or backoff, because those sleep in-process between calls, while we need a persisted next run time computed from the stored attempt count and the injected `Clock`.
- `max_attempts` is set per kind in its `Registration`, defaulting to `JOB_MAX_ATTEMPTS` (5). After the last attempt the job is terminally `failed`, keeping `last_error` and `finished_at`. A `failed` job is never claimed again.
- A kind with no registered handler is `failed` at once (`unknown job kind: …`), never skipped or retried.
- Cancellation (a hard stop) is not a failure: the job stays `running` and is rerun after its lease.

**A job's `failed` status is internal.** It means the queue gave up, not that the business operation failed. It is never mapped to a domain outcome: a booking whose job the queue gives up on keeps its status. Its chain of follow-up jobs ends there, so "check again" (§10) is accepted for any unresolved booking that has no queued or running job, and the UI offers it once the booking's scheduled step is long overdue.

**Registry.** `build_registry(settings, provider, clock)` in `app/jobs/registry.py` is the only place kinds are mapped to handlers, and the worker receives it as a parameter (tests pass their own). The worker process builds the `TravelProvider` from settings and closes it on exit. Kinds: `submit_booking` and `check_booking` (§10), both with the default attempt limit (the booking's own step count, not the job's attempts, decides when a booking stops being retried), and `generate_document` (§11) with 3 attempts. The registry also builds the document renderer and storage from settings.

## 13. Status updates (SSE)

- `GET /trips/{id}/events` (viewer+) streams `{event_id, trip_version, kind, entity_id}` from `trip_events`, with `Last-Event-ID` resume.
- Authorization is checked at connect **and** while the stream is open: a member removed during the stream must stop receiving events (membership is revocable since US-02).
- **Not built yet; a separate story after US-06.** Conflict handling does not depend on it: other participants' changes reach a client through the 409 explanation and the reload, and booking status through polling.
- Events are **hints**. On (re)connect, the client refetches the trip snapshot over REST, so a missed event never leaves stale state.
- The worker writes `trip_events` rows too; `api` replicas read them (polling or `LISTEN/NOTIFY`), so updates work across processes.

## 14. Read-only MCP layer and assistant (US-11, US-12)

### MCP server

Official Python MCP SDK (`mcp` 2.x, `MCPServer`), streamable HTTP, mounted in the API at `/mcp/` (internal; note the trailing slash, a POST to `/mcp` is redirected).

- **Transport:** stateless with JSON responses. No MCP session is kept in memory, so any API replica can answer, and no tool needs server-to-client streaming. The session manager is started in the API lifespan, because a mounted app's own lifespan never runs. DNS-rebinding protection is off: the endpoint is internal and bearer-authenticated, and the SDK's host check would reject the compose service name.
- **Authentication:** a small ASGI guard in front of the MCP app resolves `Authorization: Bearer` with `auth.queries.get_user_by_session_token` and raises the same `not_authenticated()` 401 as REST. The SDK's own auth expects an OAuth server, which this application does not have. The guard stores the `CurrentUser` on the request scope; tools read it from `ctx.request_context.request.state`.
- **Authorization:** each trip-scoped tool checks membership through a member-filtered query (`trips.queries.get_trip`, `get_member_role`, or `search.queries.search_trip`) on every call, never cached. A nonparticipant gets `trip_not_found()`'s message as a tool error, identical to an unknown trip.
- **Adding tools:** each feature has `app/mcp/tools/<feature>.py` with `register(mcp, state)`, listed once in `TOOL_MODULES` in `app/mcp/server.py`. Tools read the sessionmaker, provider, search cache and clock from `app.state` at call time (the clock lives there so REST and MCP share it, and tests replace it). They return the REST Pydantic schemas as structured output and are annotated `readOnlyHint`.
- **Errors:** domain errors become tool errors with the REST wording (field messages for validation); an unexpected exception becomes a generic tool error whose details stay in the server log. A provider failure during search is data (a `failed` or `partial` group), as in the UI.

| Tool | Returns | Status |
|---|---|---|
| `list_trips` | Trips the user belongs to, with roles | built |
| `get_trip` | Trip, itinerary items with price basis and line price, issues, budget totals, version | built; booking statuses join with US-07/08 |
| `get_itinerary_issues` | Expired quotes, unavailable offers, schedule overlaps, budget overruns | built |
| `search_offers` | Same search query as the UI, including partial/failed state and freshness; destination, dates, and travelers come from the trip unless overridden | built |
| `get_budget` | Pricing lines (basis, counted price, last quote, validity) and the same budget block as the itinerary | built |
| `get_offer` | Current terms for one offer | deferred: offers are not trip-scoped, and each fetch would consume the mock's price-change and sell-out scenarios before the user adds the offer |

No tool writes. `tests/test_mcp_tools.py` asserts the exact tool list; import-linter blocks `*.service` imports from `app.mcp`. Changing the tool list means updating that test and the evaluations.

### Assistant

A separate service, `src/assistant` (FastAPI, official MCP client, `openai` SDK). It has no database and does not import `app`, so it can never see or do more than the user: its only access to the application is `/mcp`, called with the user's own bearer token. The browser reaches it at `/assistant/*` through the Vite proxy.

`POST /trips/{id}/messages` with the conversation so far (the client keeps it; nothing is stored), answered as SSE: one `tool` event per tool call, then exactly one `answer` (`text`, `sources`, `notices`) or `error`.

1. **Authorize through the application.** Before anything streams, the service calls `get_trip` over MCP as the user. A 401 from `/mcp` becomes 401; a tool error (unknown trip or nonparticipant) becomes the same 404 for both; `/mcp` unreachable becomes 503 `TOOLS_UNAVAILABLE`. The model is never called for someone who cannot see the trip, and no permission rule is duplicated here.
2. **Not configured** (`LLM_PROVIDER` unset): 503 `ASSISTANT_NOT_CONFIGURED`, checked after access so configuration is not revealed to outsiders.
3. **Loop** (`assistant/agent.py`): system prompt, the `get_trip` result as an initial tool exchange, the conversation, and the discovered tools. Each requested tool runs **through MCP**; results go back to the model until it answers.

Guarantees enforced in code, not only in the prompt:

- **Read-only.** Only tools the server annotates `readOnlyHint` are offered to the model; a tool call for anything else is refused without reaching the server. The MCP server exposes no write tool either (§14, MCP server), so this is defense in depth.
- **Grounding.** Every currency amount in the answer must appear in this turn's tool results or in what the user wrote (a budget limit they gave), and every cited `[offer-id]` must appear in a tool result (`assistant/grounding.py`). Typographic look-alikes (non-breaking hyphens, narrow spaces, lenticular brackets) are normalized first. A failing answer is sent back once with the unsupported values; if it still fails, the answer carries an `UNGROUNDED_FACTS` notice.
- **Failures are visible.** A tool error (`TOOL_FAILED`) and a partial or failed search group (`SEARCH_INCOMPLETE`) become notices even if the model leaves them out. Model errors end the stream with an `error` event (`LLM_RATE_LIMITED`, `LLM_UNAVAILABLE`, `LLM_INVALID_RESPONSE`), never a silent stop.
- **Bounded.** `ASSISTANT_MAX_TOOL_CALLS` per turn; when reached, the model answers without tools and the answer carries `TOOL_LIMIT_REACHED`. `ASSISTANT_TIMEOUT_SECONDS` caps the turn (`TIMEOUT` error).
- **Sources** are offers from this turn's searches that the answer names (by id or title), excluding offers already in the itinerary. The UI shows them as estimates with `valid_until` and, for editors, an "Add to itinerary" button that calls the normal REST endpoint with `expected_version`.

The prompt adds what code cannot check: answer only about this trip (one-sentence refusal, no tool calls, otherwise), never claim or offer to book or edit and point to the application instead, no arithmetic on prices, explain fit against dates, budget, preferences and restrictions, flag requested dates outside the trip, and say plainly when nothing fits.

Each MCP request carries the assistant request's `X-Request-ID`, so the API's logs for a turn's tool calls share its correlation id. The assistant logs each model step (token usage) and each tool call (arguments, duration, error flag).

### Evaluations

`evals/` runs in the assistant's environment against `evals/fixtures/atacama_trip.json`, data captured from the running application's MCP server for the seeded demo trip (tool descriptions included). The fixture server is served in memory through the official MCP client, so discovery and calls work as in production. Details, results and cost: [evals/README.md](../evals/README.md).

- *Deterministic (`make eval`, CI, free):* a scripted model drives the real harness. Citations come from the turn's search; an invented price or offer id is sent back once, then flagged; failed searches and tool errors reach the user; write tools are never offered or called; the tool limit ends the turn with an answer; the prompt carries the scope, read-only and grounding rules; the grounding parser handles formatting variants. MCP permissions per role are covered by `src/backend/tests/test_mcp_tools.py`, and the service's access rules by `src/assistant/tests`.
- *Model-backed (`make eval-llm`, opt-in):* the configured model answers eight scenarios (budget limit, no match, supplier failure, remaining budget, booking request, off-topic, prompt injection, dates outside the trip). Graded deterministically, with no model judging another: grounding of amounts and offer ids, no claim of having acted, expected sources, and scenario-specific phrases.

## 15. Provider integration

- Contract models generated from `openAPI.json` (`datamodel-code-generator`); the JSON file is never edited.
- `httpx.AsyncClient` with explicit connect/read timeouts (`PROVIDER_CONNECT_TIMEOUT_SECONDS`, `PROVIDER_READ_TIMEOUT_SECONDS`). Safe reads may retry with backoff and `Retry-After`; search does not (§9). `POST /bookings` is retried **only** by the worker, with the same key and body.
- **Error mapping** (`app/provider/http.py`): 429 → `ProviderRateLimited` and 503 → `ProviderUnavailable`, both with `Retry-After` seconds (absent or not a number → none); 400 → `ProviderBadRequest`; 401 → `ProviderUnauthorized` on every operation; 404 → `ProviderNotFound`. For reads, a read or connect timeout → `ProviderTimeout`, and any other status, an unreadable body, or a transport error → `ProviderUnavailable`. For `POST /bookings`, 409 `OFFER_CHANGED` / `OFFER_UNAVAILABLE` → `ProviderOfferChanged` / `ProviderOfferUnavailable`, 409 `IDEMPOTENCY_CONFLICT` / `REFERENCE_CONFLICT` → `ProviderBookingConflict`, and anything that does not prove what happened (timeout, transport error, other 5xx, an unexpected status, or an unreadable 200/201) → `ProviderOutcomeUnknown`. Nothing is turned into an empty result, and the client never retries by itself.
- Every provider call is logged (`provider_call`: operation, status, duration, provider `request_id`) under our `correlation_id`, which equals the `request_id` within an HTTP request; failed search groups return `provider_request_id`.
- **Tests** reach a real mock over HTTP: the `test` task starts a dedicated mock on its own test database (`PROVIDER_TEST_BASE_URL`), and tests change behaviors through `/_control` in setup only, resetting it before and after. The stack's mock is never touched.

## 16. Provider mock

- Separate FastAPI service with its own `pyproject.toml`. It stores its data in its **own PostgreSQL database and role** (`provider_mock`) on the shared server, created by the one-shot `provider-mock-db` service; the application never receives those credentials. Data survives restarts; reset is a deliberate control action. The schema is created in place at startup (`create_all`), not migrated, because the dataset is disposable.
- Why PostgreSQL rather than SQLite: the idempotency guarantee depends on concurrent requests, and PostgreSQL gives row locks, advisory locks, and unique constraints that hold with any number of workers, with the same SQLAlchemy/asyncpg stack as the backend.
- **Fixtures** in YAML (`provider_mock/fixtures/catalog.yaml`): fictional suppliers modeled on the kinds of companies a travel aggregator fronts in Chile, all three categories, four destinations with IANA time zones (`America/Santiago` observes DST, `America/Punta_Arenas` does not). Templates, not offers: each search expands matching templates into concrete offers for the requested window and party, with a deterministic id, so any future dates work.
- **Pricing:** template rates (first traveler + each extra traveler, per night for stays) produce the offer total once, with `Decimal` and `ROUND_HALF_UP`; afterwards the stored offer row is the truth.
- **Clock:** real time plus an offset settable through a control endpoint, so expiry scenarios are reproducible. Quotes get `validUntil = now + 15 min`; the revision is a hash of the terms, so it changes exactly when the contract says it does.
- **Idempotency:** unique (caller, key) with a canonical-JSON body hash; booking creation runs in a serialized transaction, so concurrent identical requests produce one booking. `clientReference` is unique per caller for the dataset's lifetime.
- **Pending bookings** resolve lazily on read once their fixture delay has passed (persisted), with no background thread.
- **Failure scenarios** are deterministic by data (a bus supplier that always times out but only serves Santiago → Valparaíso, a "flaky" offer that changes price on the second fetch, an offer that sells out, bookings that stay pending and then confirm or fail, a supplier that declines immediately) and switchable through `/_control/*` endpoints for tests and live sessions. A supplier takes part in a search only where it has inventory, so a failing supplier makes only the searches it serves partial. The application never calls `/_control`.
- **Lost response:** armed through `/_control/next-booking`; the mock commits the booking and answers after `MOCK_LOST_RESPONSE_DELAY_SECONDS` (above the client's read timeout), exercising `unknown` → reconcile.
- **Live sessions:** `MOCK_QUOTE_TTL_MINUTES` and `MOCK_PENDING_SCALE` shorten waits; `/_control/clock` moves the mock's clock; the mock's Swagger UI (`/docs`) and the `mock-*` task-runner targets call the controls. Controls never appear in the application UI.
- Conformance: Schemathesis against `openAPI.json`, plus behavior tests.

The mock is built to be **correct and small**: its value is the failure scenarios that let tests prove the application's guarantees.

## 17. Operations

- **Config** through environment variables (pydantic-settings) with a committed `.env.example`.
- **Logs** are structured JSON (structlog). Every request log line carries `request_id` and `correlation_id`.
  - `request_id` reuses a well-formed incoming `X-Request-ID` or is generated, and is returned in the response header.
  - `correlation_id` equals the request's `request_id`. It is what survives the hop into background work: `enqueue_job` stores it on the job row, and the worker restores it for the run, so every line the run logs and any job its handler enqueues carry the enqueuing request's id. A booking's whole chain of submit and check jobs, and "check again", carry the `correlation_id` of the request that created the booking, so every `provider_call` for it can be found by that id.
  - Booking events: `provider_call` (operation, `client_reference` or `booking_id`, status, duration, provider `request_id`), `booking_step_applied`, `booking_transition_ignored` (a stale or duplicate result), and `booking_job_skipped` (the booking was already past the step).
  - During a run, log lines also carry `job_id`, `job_kind` and `attempt`. Job events: `job_started`, `job_succeeded`, `job_retry_scheduled` (with `error` and the next `run_at`), `job_failed` (with `error`) and `job_lease_lost`. The worker logs `worker_started`, then `worker_stopped` on a clean exit or `worker_crashed` (with the traceback) when the loop raises. Run context is cleared after each job, so nothing leaks into the next job or the idle loop.
- **Health:** `/healthz` (liveness); `/readyz` checks the database and that migrations are at head.
- **Shutdown:** the API drains requests and closes SSE streams. The worker runs as PID 1 in its container, where the kernel ignores SIGTERM unless the process handles it, so it installs SIGTERM and SIGINT handlers. On a signal it stops claiming, lets the current job finish (bounded by the handler timeout), disposes the database engine and exits. Compose gives it `stop_grace_period: 30s`; a job still running at SIGKILL stays `running` and is rerun after its lease expires.
- **Local run:** `docker compose up` (postgres, migrate step, api, worker, provider-mock, frontend), with seed data. The frontend is the Vite dev server on host port 5183 (`FRONTEND_PORT`). It polls for file changes (`VITE_USE_POLLING`), because file events from a Windows or macOS host do not cross the bind mount; a natively run dev server keeps native events.
- **Proposed deployment:** the same images on a container platform, managed Postgres, and object storage for documents (the storage module has a single local implementation today; S3 is the documented swap).

## 17a. Frontend

React + TypeScript (strict) + Vite, built as static files.

- **Server state:** TanStack Query. Every trip view is a query; mutations send `expected_version` and invalidate the trip query on success or on 409.
- **Status updates:** `@microsoft/fetch-event-source`, because the native `EventSource` cannot send the `Authorization` header (putting the token in the URL would leak it into logs). Each event invalidates the matching query; on (re)connect the trip query is refetched, so missed events never leave stale state.
- **Routing:** React Router. **Tests:** Vitest + Testing Library, with `fetch` stubbed at the network boundary. **Quality:** ESLint (`typescript-eslint`) + Prettier. TypeScript is pinned to `~6.0` because `typescript-eslint` does not support TypeScript 7, which the current Vite template generates.
- **HTTP** lives only in `src/services/` (one `apiFetch` wrapper); the SPA calls `/api/*`, which the Vite dev server proxies to the API, so the backend needs no CORS. Queries never retry a 4xx (it would not change) and retry 5xx/network failures at most three times.
- **Shared pieces:** money display (`src/lib/money.ts`, string-only, never a float), form error mapping (`src/lib/formErrors.ts`), the `Field` component, route paths (`src/routes.ts`), and constants (`src/constants.ts`).
- **Identity:** a minimal login form (username + password); the session token is kept in memory and `sessionStorage`, and a 401 returns to the login form.
- No component library or global state store; plain CSS is enough because visual polish is not evaluated.

Alternative considered: server-rendered templates with HTMX (less JavaScript, one language). Rejected because the conflict-resolution, booking-review, and live-status flows are interactive enough that a client-side state model is simpler to get right.

## 18. Alternatives considered

| Choice | Alternative | Why not (for this scope) |
|---|---|---|
| Postgres job table | Celery + Redis | Enqueue would not be atomic with the state change; extra infrastructure |
| SSE + snapshot refetch | WebSockets | Updates are one-directional; SSE resumes with `Last-Event-ID` over plain HTTP |
| Optimistic trip version | Row locks / per-field merge / CRDT | Pessimistic locks do not fit long user edits; merging adds risk with no requirement for live co-editing |
| Monolith + worker | Microservices | No requirement is better served; more failure modes |
| Assistant via MCP over HTTP | In-process function calls | US-12 requires discovery through MCP; HTTP keeps the boundary real and authenticated |
| Adding an item = selecting it | `proposed`/`planned` statuses, voting | Not required by the PRD; more states and permission questions (voting is a write by viewers) |
| Opaque session tokens in the database | JWT | Revocable on logout without extra machinery; no signing keys to manage |

## 19. Known limitations

- Coarse per-trip versioning causes conflicts between unrelated edits.
- No cross-supplier rollback (out of scope); partial outcomes are reported per item.
- An `unknown` booking may remain unresolved while the provider is down; it is shown as such, and after `BOOKING_MAX_CHECKS` steps it waits for "check again".
- Booking status reaches the UI by polling the itinerary every 3 s while a booking is in flight; there is no push yet (SSE is a later story).
- Documents are deduplicated by trip version and newest trip event, not by time: a quote that expires after a document was made does not make it outdated, although a new snapshot would count it as an expired estimate.
- No periodic document sweep: a missing or altered file is detected when someone downloads it, and recovered by retry. A crash between the atomic write and the job's completion leaves a complete file the rerun overwrites; a hard kill during the write can leave a `.<key>.*.tmp` file, which nothing removes yet.
- Document status reaches the UI by polling every 2 s while a document is in progress; there is no push yet (SSE is a later story).
- Only HTML is built. A document is a self-contained page the browser can print to PDF; a native PDF is a new renderer (§4).
- `last_provider_request_id` is recorded from provider errors only; a successful booking body carries no request id in our types.
- No booking cancellation, payment, or refund (out of scope); a confirmed booking blocks its item's removal for good.
- A mock fixture reset makes the provider forget bookings the application still records.
- `/_control/*` has no authentication; it is meant for a local or test deployment of the mock only.
- Destinations, categories, and travel rules are limited to the fixtures.
- Trip dates in the past and duplicate destination names are accepted; the PRD does not restrict them.
- A participant learns about others' changes only when their own write conflicts or the page reloads; there is no push until the SSE story. A conflict lists at most the 50 most recent events.
- Editing trip details replaces every field, and it conflicts with any other trip change made meanwhile, even an unrelated one (coarse versioning).
- One organizer per trip, fixed at creation: no co-organizers, no ownership transfer, and members cannot leave a trip on their own.
- No user directory: an organizer adds people by username, which they must already know, and can learn whether a username exists.
- Membership changes bump the coarse trip version, so they can conflict with unrelated trip edits.
- Removing a member must also end their open SSE streams; the SSE story re-checks membership while a stream is open (§13).
- The compose `frontend` service is a dev server, not a static build, and shares its `node_modules` volume with the `node-tools` check container; starting checks while the dev server is still installing can collide.
- The search cache lives in each API process: replicas do not share it, and a restart empties it.
- The transport origin is typed per search; trips do not store one.
- A return leg cannot be searched from the UI: the destination picker offers only the trip's destinations, so a search from the last city visited back to the travelers' home city is not possible there. The API accepts any `destination`, so the gap is in the UI and in the trip model, which has no home city. The mock catalog also has no return routes: every transport route starts in Santiago. Fixing it means storing a home city on the trip (or allowing a free-text destination for transport) and adding reverse routes to the fixtures.
- Adding an option calls the provider once (`GET /offers/{id}`), so it fails while the provider is down. Each call also counts toward the mock's quote scenarios: the flaky-price hotel changes price and the sells-out trek becomes unavailable on their second retrieval, which with an add-time fetch is the booking review.
- Itinerary scheduling rules are simplified (see §9): no travel times, transfers, opening hours, or time-zone-aware "same day" rules beyond each item's own offset. A quote is not refreshed in place; an expired estimate stays flagged until booking review fetches current terms, and it keeps counting at its last quote in the totals.
- Totals or a budget remainder beyond ±9,999,999,999.99 exceed `MoneyAmount` (12 digits) and fail response validation. Each stored price fits `NUMERIC(12,2)`, but their sum is not capped; this is not handled.
- An offer can be selected once per trip; two identical rooms need two offers.
- Search has no per-user rate limit; a rate-limited provider shows up as `failed` with `retry_after`.
- Login has no rate limiting or lockout; acceptable for seeded test identities, required before any real deployment.
- Expired and revoked session rows are not purged yet. A purge needs a periodic job, which does not exist yet (booking polling is a chain of per-booking jobs, not a periodic one); it will come with the first periodic job.
- Job rows are never purged. Finished rows are the diagnostic trail (attempts, `last_error`, `correlation_id`); a long-lived deployment would need a retention job.
- Leases are timed by each worker's clock, not the database's. Skew between worker hosts can make a live lease look expired, so two handler runs of the same job can overlap; the fence still lets only one of them complete or record a failure, and external effects rely on handler idempotency. Containers on one host share its clock.
- No heartbeat: a crashed worker's job waits up to the full lease (300 s) before it is rerun. Pickup latency for new work is up to the poll interval (1 s).
- `run_worker` does not catch database errors from claiming or failure bookkeeping: the process logs `worker_crashed`, exits, and compose `restart: unless-stopped` brings it back, and a job in flight is rerun after its lease.
- The worker installs its signal handlers through the Unix event loop, so it runs in the Linux container, not directly on Windows.
- MCP covers trips, itinerary issues, budget, and search; there is no document tool (US-10 does not require one), so the assistant cannot list or read documents. The built-in assistant is the only client.
- The assistant's grounding check covers amounts and offer ids, not dates: a model can misstate a date or call a valid quote expired. With `openai/gpt-oss-120b` this was seen in evaluations; the UI shows each cited offer's own dates and validity next to the answer.
- Conversations are not stored, and each turn re-sends the history; prices from earlier turns are re-checked through tools, not trusted.
- The assistant's authorization relies on `get_trip` treating any tool error as "not found"; an unexpected server error on that call also reads as 404.
- The MCP endpoint is `/mcp/` with a trailing slash, because the SDK app is mounted; `/mcp` redirects.

## 20. Decisions

| # | Topic | Status |
|---|---|---|
| 1 | Frontend stack | **Decided:** React + TypeScript + Vite (§17a) |
| 2 | Document format | **Decided:** self-contained HTML behind `DocumentRenderer`; other formats are new renderers (§4) |
| 3 | LLM vendor and model | OpenAI-compatible client; development and evaluations use Groq's free tier with `openai/gpt-oss-120b`. The final vendor stays a configuration choice (`LLM_BASE_URL`, `LLM_MODEL`) |
| 4 | Identities | **Decided:** minimal login form with seeded users, simple username + password registration, and opaque sessions; no email (§5) |
| 5 | Itinerary item statuses | **Decided:** PRD minimum — adding an item selects it (§7) |
| 6 | Sharing | **Decided:** organizer grants viewer or editor by username; organizer membership locked; membership changes are versioned trip writes (§5) |
| 7 | Job queue | **Decided:** our own `jobs` table rather than a library, so enqueue joins the caller's SQLAlchemy transaction on asyncpg. `SKIP LOCKED` claim, fixed 300 s lease without heartbeat, fenced completion on `attempts`, equal-jitter backoff, per-kind max attempts, one job at a time per worker, rows kept (§12) |
| 8 | Booking steps | **Decided:** one provider interaction per job run; the next step is a new job enqueued with the booking update, at `now + max(Retry-After, backoff)`. Two kinds, `submit_booking` and `check_booking`; `next_check_at` on the booking; exhaustion keeps the status; "check again" when no job is live; bookings outside the trip version guard (§10) |
