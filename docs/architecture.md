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
  FE[Frontend SPA] -- REST + SSE --> API
  subgraph Backend image
    API[api: FastAPI<br/>REST, SSE, assistant, /mcp internal]
    W[worker: job runner]
  end
  API <--> DB[(PostgreSQL)]
  W <--> DB
  W --> FS[(document volume)]
  API --> FS
  API -- HTTP, OpenAPI contract --> MOCK[provider-mock: FastAPI]
  W -- HTTP, OpenAPI contract --> MOCK
  MOCK <--> MDB[(provider_mock database)]
  API -- assistant: MCP client over streamable HTTP --> API
  API -- LLM API --> LLM[(LLM provider)]
```

| Process | Responsibility |
|---|---|
| `api` | REST API, SSE status stream, assistant endpoint, and the MCP server at `/mcp`. Stateless; can run multiple replicas. |
| `worker` | Same image, different entrypoint. Runs persisted jobs: booking submission, reconciliation, pending-booking polling, document generation, storage sweep. |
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

## 4. Backend modules

```
src/backend/app/
  core/        config (pydantic-settings), db session, auth, errors, logging, request ids
  trips/       trips, destinations, members, roles
  itinerary/   items, ordering, quote refresh, optimistic version checks
  planning/    pure functions: pricing totals, itinerary issues (no I/O)
  provider/    the only HTTP client for the provider; generated contract models
  search/      search orchestration, short-lived result cache, freshness metadata
  bookings/    booking intents, state machine, submission/reconciliation handlers
  documents/   snapshot, rendering, storage, sweep
  jobs/        job table, claim/lease loop, retry policy
  events/      trip event log, SSE endpoint
  mcp/         read-only MCP tools (call read queries only)
  assistant/   LLM loop that consumes /mcp as a client
```

Layering: `router → service → SQLAlchemy model`. No repository layer. Read-only functions live in `<module>/queries.py`; functions that write live in `<module>/service.py`. `planning/` holds the pure calculation code so it is unit-testable without a database.

### Extension points

External systems and interchangeable formats sit behind interfaces we own (`typing.Protocol`), with the implementation chosen from settings in one place and injected:

| Interface | Methods (sketch) | Implementations now | Later, without touching callers |
|---|---|---|---|
| `TravelProvider` | `search` (built); `get_offer`, `create_booking`, `get_booking`, `get_booking_by_reference` arrive with bookings | HTTP client for `openAPI.json` (`TRAVEL_PROVIDER=http`) | Another provider or contract version |
| `LLMClient` | `complete(messages, tools) -> reply` (reply = text and/or tool calls, in our types) | Scripted fake for evals; first real vendor chosen when the assistant is built | Any vendor or local model |
| `DocumentRenderer` | `format`, `content_type`, `extension`, `render(snapshot) -> bytes` | HTML | PDF, Markdown |

**Documents as a black box.** The rest of the system only builds a `DocumentSnapshot` (our dataclass: trip, itinerary, pricing lines, totals, booking statuses, trip version, snapshot time) and hands it to the configured `DocumentRenderer`, which returns bytes plus content type and extension. Storage, hashing, statuses, and downloads never look inside. Templates (Jinja2) live inside the HTML renderer. Changing format means adding a renderer and setting `DOCUMENT_FORMAT`; nothing else changes.

**LLM as a black box.** The assistant owns the prompt, the MCP session, and the tool loop; `LLMClient` only turns messages and tool definitions into a reply, and maps the vendor's errors to our own (`LLMUnavailable`, `LLMRateLimited`, `LLMInvalidResponse`) instead of returning empty values. Vendor and model come from settings (`LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_API_KEY`). A likely first implementation is an OpenAI-compatible chat client with a configurable base URL, which covers several hosted and free options (for example the Hugging Face inference router or a local Ollama) with one implementation; the model must support tool calling.
| `DocumentStorage` | `write_atomic`, `open`, `exists`, `delete`, `list` | Local filesystem | Object storage (S3) |
| `Clock` | `now()` | System clock | Controllable clock in tests |

Interfaces use our types; vendor SDK types and HTTP details stay inside the implementation. Every implementation passes the interface's contract tests. Only the implementations listed as "now" are built.

**Provider as a black box.** `app/provider/interface.py` holds the `TravelProvider` Protocol and everything that crosses it: `SearchQuery`, `Offer` (price as `Decimal`, aware datetimes), `SupplierWarning`, `SearchOutcome`, and the exceptions `ProviderUnavailable`, `ProviderTimeout`, `ProviderBadRequest`, `ProviderRateLimited(retry_after)`, each carrying the provider's `request_id`. `app/provider/http.py` implements it with the models generated from `openAPI.json` (`app/provider/contract.py`, checked by a drift test). `app/provider/factory.py` is the one place that reads `TRAVEL_PROVIDER`, builds the implementation once per app (one shared `httpx.AsyncClient`, closed on shutdown), and serves it through the `get_travel_provider` dependency. Search code never sees a URL, status code, or contract model. `tests/test_travel_provider_contract.py` runs the same suite on the test fake and on the HTTP client against the real mock.

### Boundary enforcement

Enforced with `import-linter` in `make check`:

- Nothing under `app/` imports `provider_mock`.
- Only `app.provider` performs HTTP calls to the provider: no other module imports `httpx`, `app.provider.contract`, or `app.provider.http` directly (callers reach the implementation only through the factory).
- `app.core` imports no feature module, `app.provider` and `app.search` included.
- `app.mcp` may import `*.queries`, never `*.service`.

## 5. Identity and authorization

- **Minimal login.** Seeded test users (organizer, editor, viewer, outsider) with demo passwords. `POST /auth/login` (username + password) returns an opaque session token: random, stored hashed in `sessions` with an expiry, sent as `Authorization: Bearer`. `POST /auth/logout` revokes it. Passwords are hashed with a standard library (Argon2). No registration, email, password reset, or invitations; trip membership is managed by organizers among existing users.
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

Planned entry points, not built yet. Each must authorize through `require_trip_role` with the role shown, and its own story adds a row to the matrix test (or, for MCP tools, an equivalent per-role test):

| Entry point | Minimum role | Story |
|---|---|---|
| Trip and itinerary edits | editor | US-04, US-06 |
| Booking requests | editor | US-07, US-08 |
| Start document generation | editor | US-09 |
| Document downloads | viewer | US-10 |
| SSE `GET /trips/{id}/events` | viewer, re-checked while the stream is open (§13) | the SSE story |
| MCP tools | viewer, via `get_member_role` for the acting user | US-11, US-12 |

## 6. Data model

All money is `NUMERIC(12,2)` mapped to `Decimal`, using the shared types in `app/core/money.py` (`MoneyNumeric` for columns, `MoneyAmount` for Pydantic, serialized as a two-decimal string; `Currency.USD`). All timestamps are `timestamptz`. UUID primary keys. Schema changes go through Alembic.

| Table | Key columns | Notes |
|---|---|---|
| `users` | id, username (unique), display_name, password_hash | Seeded test users |
| `sessions` | id, user_id, token_hash (unique), expires_at, revoked_at | Opaque login sessions |
| `trips` | id, name, starts_on, ends_on, travelers, budget_amount, **version**, created_at | Aggregate root; `version` starts at 1 and guards all trip and itinerary edits. Check constraints: `ends_on >= starts_on`, travelers 1–20 (the provider's search bounds), budget ≥ 0 |
| `trip_destinations` | trip_id, position, name | One or more, ordered by position; unique (trip_id, position) |
| `trip_members` | trip_id, user_id, role | Unique (trip_id, user_id). Deleted when a member is removed; the event log keeps the history |
| `itinerary_items` | id, trip_id, position, offer_id, category, quote_snapshot (jsonb), quoted_price, quote_revision, valid_until, starts_at, ends_at, quoted_at | The last quote the group saw; never treated as confirmed |
| `trip_events` | id (bigint identity), trip_id, trip_version, kind, actor_id, payload, created_at | Append-only log; feeds SSE and conflict explanations. Kinds: `trip_created` (written with the trip at version 1), `member_added`, `member_role_changed` (payload includes `previous_role`), `member_removed` |
| `bookings` | id, trip_id, itinerary_item_id, intent_id, client_reference (unique), idempotency_key (unique), accepted_offer (jsonb), accepted_price, accepted_revision, status, provider_booking_id, failure_code, failure_message, last_provider_request_id, correlation_id, timestamps | Never deleted |
| `documents` | id, trip_id, trip_version, snapshot (jsonb), status, storage_key, sha256, size_bytes, error, correlation_id, timestamps | Never deleted |
| `jobs` | id, kind, payload, status, run_at, attempts, locked_until, last_error | Postgres-backed queue |
| `search_cache` | request_hash, response (jsonb), searched_at, expires_at | Short TTL; never used for booking |

## 7. Option lifecycle

```
Search result  ──add──▶  Itinerary item  ──book──▶  Booking
(ephemeral)              (persisted, shared)        (intent + provider outcome)
```

1. **Search result.** Ephemeral: compared and discarded freely; not stored as trip data (only in the short search cache). Any participant can search.
2. **Itinerary item** (editor+). Adding an option means selecting it for the plan (the PRD minimum): it counts in totals and conflict checks and can be booked. Stores the stable `offerId` and a **quote snapshot** (price, revision, `validUntil`, schedule, restrictions, `quoted_at`). Always shown as an estimate with its age, and as an expired estimate after `validUntil`.
   - **Refresh quote** calls `GET /offers/{offerId}`, replaces the snapshot, and bumps the trip version.
   - **Removal is blocked** while the item has a booking in `submitting`, `unknown`, `pending`, or `confirmed` (409 `ITEM_HAS_ACTIVE_BOOKING`). Cancellation is out of scope, so removing it would hide a booking that still exists at the provider. Items whose bookings are all `failed` or `rejected` can be removed; those booking rows remain as history.
3. **Booking.** Exists only after an editor requests it for an itinerary item and confirms the **current** terms (section 10).

Quotes last minutes; group decisions take longer. The design therefore never assumes an offer is unchanged — booking always re-checks live. Candidate lists (`proposed` vs `planned`) and voting are possible extensions, not built: neither is required by the PRD.

## 8. Concurrent editing (US-06)

- Every itinerary or trip mutation sends `expected_version`.
- In one transaction: `UPDATE trips SET version = version + 1 WHERE id = :id AND version = :expected`; if zero rows → **409 `VERSION_CONFLICT`** with the current trip and the `trip_events` since the client's version ("Ana removed the hotel at v12").
- The change, the version bump, and the `trip_events` row commit together. The client knows its change was saved only when it receives the new version.
- `trips.service.record_trip_change` implements the check, the bump and the event, and every trip write reuses it. Membership writes (US-02) are the first users. It runs **before** the write touches any other row a concurrent writer could change, so writers queue on the trip row and the loser gets a 409 instead of an error from a row the winner already changed. Until US-06, the 409 body carries only `details.current_version`; US-06 adds the events since the client's version.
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

- **Pricing lines.** One line per itinerary item with a price basis: `confirmed` (the booking's accepted price), `pending`/`unknown` (accepted price, shown as not yet confirmed), `estimate` (last quote), `expired estimate` (quote past `validUntil`).
- **Totals.** Confirmed total, outstanding estimates, projected total, budget remaining. Offer prices are already totals for the party and the whole stay or segment; nothing is multiplied by nights or travelers.
- **Rounding.** Provider amounts have exactly two decimals, so sums are exact. Derived values (for example per-traveler display) use `ROUND_HALF_UP` to cents and are display-only.
- **Itinerary issues.** Overlapping intervals among itinerary items (compared as instants, using offsets), items outside the trip dates, party size mismatch, expired quotes, missing categories (for example nights without accommodation), budget exceeded. These simplified rules are listed in the README.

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

1. **Review.** `POST /trips/{id}/items/{item}/booking-review` fetches `GET /offers/{offerId}` live and returns current terms plus a diff against the item's quote. A changed price or revision requires explicit acceptance in the UI; an unavailable offer cannot proceed.
2. **Request.** `POST /trips/{id}/bookings` with `{item_id, offer_id, revision, price}` and a client-generated `intent_id` (protects against double-clicks). In one transaction: insert the booking (`submitting`, new `client_reference` and `idempotency_key`) and a `submit_booking` job. **The intent is persisted before the provider is called**, so the application can never lose track of a booking the provider accepted. A partial unique index allows only one non-terminal or confirmed booking per itinerary item, so two editors cannot book the same item twice. Returns 202.
3. **Submit (worker).** `POST /bookings` with the stored key:
   - 201/200 → adopt `pending`/`confirmed`/`failed`.
   - 409 `OFFER_CHANGED` / `OFFER_UNAVAILABLE` / 400 → `rejected`.
   - 429/503 → stay `submitting`, retry with backoff (`Retry-After` respected).
   - timeout / connection error / other 5xx → `unknown`, schedule reconcile.
   - 409 `IDEMPOTENCY_CONFLICT` / `REFERENCE_CONFLICT` → should not happen; mark `unknown` and reconcile by reference.
4. **Reconcile (worker).** Always starts with `GET /bookings/by-reference/{ref}` (`clientReference` is unique for the dataset's lifetime, while idempotency keys are only guaranteed for seven days):
   - 200 → adopt the provider status.
   - 404 → replay `POST /bookings` with the **same key and body**. The provider resolves the key before checking terms, so an earlier accepted request is returned (200). A 409 `OFFER_CHANGED` on replay therefore proves no booking exists for that key → `rejected`.
5. **Pending.** Poll `GET /bookings/{id}` with backoff until terminal.
6. **Exhaustion.** After N attempts the booking **stays `unknown`** with a "check again" action. It is never converted to `failed` without evidence.

A new attempt after `rejected` or `failed` is a new intent with a new key and reference; earlier records stay visible. Partial results across items (one confirmed, one failed) are shown per item, with next steps.

**Provider durability.** Per the contract, accepted bookings survive transport failures and provider restarts, terminal outcomes never reverse, and snapshots are immutable. The only way the provider "forgets" a booking is a deliberate mock fixture reset; the application then keeps its own record and shows reconciliation as unresolved (a documented limitation).

## 11. Documents (US-09, US-10)

### Fidelity to a point in time

- `POST /trips/{id}/documents` (editor+) snapshots the trip, every itinerary item with its booking status and price basis, totals, and budget comparison at the current `trip_version`, in the same transaction that creates the `documents` row (`queued`) and its job. A repeated request for the same version returns the existing non-failed document.
- The worker renders from the **snapshot**, never from live data. Later edits therefore cannot change an existing document; a newer state produces a **new** document with a new id.
- The document states the trip version and the snapshot time. Booking statuses and prices are as of that moment (a booking pending at snapshot time stays "pending" in that document).
- The document list marks a document **outdated** when `document.trip_version < trip.version` and offers generating a new one; older documents remain downloadable as history.

### Storage integrity (row ↔ file)

- Write to a temporary file → fsync → atomic rename to `documents/{id}.{ext}` → compute sha256 and size → mark `ready` in a transaction. A crash before the commit leaves the job's lease to expire; the job reruns and overwrites or sweeps the orphan.
- Download (viewer+) verifies that the file exists and the hash matches. If not, the document is marked `failed (FILE_MISSING | HASH_MISMATCH)` and is never served as valid.
- The snapshot lives in the database, so a failed or missing file can be regenerated with identical content.
- A periodic sweep reconciles in both directions: `ready` rows without a valid file → `failed`; files without a row → deleted; `generating` jobs with an expired lease → retried.
- States: `queued`, `generating`, `ready`, `failed`; a failed document can be retried.

## 12. Jobs

- Prefer an existing Postgres-backed queue library (for example procrastinate) if, at bootstrap, it supports enqueueing inside the application's transaction and lease-style recovery; otherwise a minimal table, as below.
- `jobs` table claimed with `SELECT … FOR UPDATE SKIP LOCKED`, with a lease (`locked_until`). A crashed worker's job becomes claimable again when its lease expires.
- Jobs are enqueued in the same transaction as the state change that requires them (transactional outbox): never a booking without its job, or a job without its booking.
- Handlers are idempotent: booking handlers rely on the provider's idempotency key, document handlers on the atomic-rename protocol.
- Exponential backoff with jitter; a maximum number of attempts per kind.

## 13. Status updates (SSE)

- `GET /trips/{id}/events` (viewer+) streams `{event_id, trip_version, kind, entity_id}` from `trip_events`, with `Last-Event-ID` resume.
- Authorization is checked at connect **and** while the stream is open: a member removed during the stream must stop receiving events (membership is revocable since US-02).
- Events are **hints**. On (re)connect, the client refetches the trip snapshot over REST, so a missed event never leaves stale state.
- The worker writes `trip_events` rows too; `api` replicas read them (polling or `LISTEN/NOTIFY`), so updates work across processes.

## 14. Read-only MCP layer and assistant (US-11, US-12)

### MCP server

Official Python MCP SDK, streamable HTTP, at `/mcp` (internal), bearer-authenticated as the acting user.

| Tool | Returns |
|---|---|
| `list_trips` | Trips the user belongs to, with roles |
| `get_trip` | Trip, itinerary, booking statuses, version |
| `get_budget` | Pricing lines and totals (estimate vs confirmed) |
| `get_itinerary_issues` | Conflicts, gaps, expired quotes |
| `search_offers` | Same search service as the UI, including partial/failed state and freshness; destination, dates, and travelers come from the trip unless overridden |
| `get_offer` | Current terms for one offer |

No tool writes. A test asserts the exact tool list; import-linter blocks `*.service` imports from `app.mcp`. Tool results are compact and self-describing for a model (for example "estimated price, valid until …", "partial: supplier-b did not respond"). Tool failures return MCP errors with a readable message, never an empty success.

### Assistant

`POST /trips/{id}/assistant/messages` (viewer+), streamed back to the UI over SSE.

1. Authenticate and `require_trip_role(viewer)`; nonparticipants get 404 and the LLM is never called.
2. Open an MCP client session to `/mcp` with the caller's token; `tools/list` discovers the tools.
3. Run the loop: send the system prompt, trip context (id only), the user message, and the discovered tools to the LLM; execute each requested tool **through MCP**; feed results back; stop when the model answers.
4. Stream progress events ("checking the trip…") and the final answer with its **sources** (offer ids cited), so the UI can link them to "add to itinerary" — an action the user performs through REST.

Rules in the system prompt: every price, availability, or booking claim must come from a tool result; say when nothing suitable is found; report tool failures and missing information; explain fit against dates, budget, preferences, and restrictions; never claim to book or edit.

Limits: maximum tool calls per turn and a total timeout; on exhaustion the assistant answers with what it has and says so. Conversations are not persisted.

Configuration: `LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_API_KEY` from the environment (never committed); the vendor is swappable through `LLMClient` (§4). Without a configured provider the application still starts; the assistant reports "not configured", while MCP tools and deterministic evaluations still work. The MCP server is ours and does not depend on the LLM vendor.

Every turn logs, under one `correlation_id`: the message, each tool call with arguments and duration, provider `requestId`s, and token usage.

### Evaluations

- *Deterministic (CI, free):* tool permissions per role and for nonparticipants; the read-only tool list; search relevance on fixtures; assistant orchestration with a scripted fake LLM (tool errors are surfaced, an empty result produces "nothing found", loop limits hold).
- *Model-backed (opt-in, `make eval-llm`):* a scenario set (tight budget, no matches, supplier failure, conflicting dates). Graded by a deterministic **grounding check** (every price and offer id in the answer appears in that run's tool outputs) plus rubric checks. Setup and approximate cost are documented.

## 15. Provider integration

- Contract models generated from `openAPI.json` (`datamodel-code-generator`); the JSON file is never edited.
- `httpx.AsyncClient` with explicit connect/read timeouts (`PROVIDER_CONNECT_TIMEOUT_SECONDS`, `PROVIDER_READ_TIMEOUT_SECONDS`). Safe reads may retry with backoff and `Retry-After`; search does not (§9). `POST /bookings` is retried **only** by the worker, with the same key and body.
- **Error mapping** (`app/provider/http.py`): 429 → `ProviderRateLimited` with `Retry-After` seconds (absent or not a number → none); 400 → `ProviderBadRequest`; a read or connect timeout → `ProviderTimeout`; any other non-200, an unreadable body, or a transport error → `ProviderUnavailable`. Nothing is turned into an empty result.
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
- **Logs** are structured JSON with `request_id` and `correlation_id`, propagated from request → job → provider call.
- **Health:** `/healthz` (liveness); `/readyz` checks the database and that migrations are at head.
- **Shutdown:** the API drains requests and closes SSE streams; the worker stops claiming jobs and finishes or abandons the current one (its lease expires).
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
- An `unknown` booking may remain unresolved while the provider is down; it is shown as such.
- A mock fixture reset makes the provider forget bookings the application still records.
- `/_control/*` has no authentication; it is meant for a local or test deployment of the mock only.
- Destinations, categories, and travel rules are limited to the fixtures.
- Trip dates in the past and duplicate destination names are accepted; the PRD does not restrict them.
- Editing trip details arrives with US-06; until then only membership changes write to a saved trip, and their 409 `VERSION_CONFLICT` carries only `current_version`.
- One organizer per trip, fixed at creation: no co-organizers, no ownership transfer, and members cannot leave a trip on their own.
- No user directory: an organizer adds people by username, which they must already know, and can learn whether a username exists.
- Membership changes bump the coarse trip version, so they can conflict with unrelated trip edits.
- Removing a member must also end their open SSE streams; the SSE story re-checks membership while a stream is open (§13).
- The compose `frontend` service is a dev server, not a static build, and shares its `node_modules` volume with the `node-tools` check container; starting checks while the dev server is still installing can collide.
- The search cache lives in each API process: replicas do not share it, and a restart empties it.
- The transport origin is typed per search; trips do not store one.
- Search has no per-user rate limit; a rate-limited provider shows up as `failed` with `retry_after`.
- Login has no rate limiting or lockout; acceptable for seeded test identities, required before any real deployment. Expired and revoked session rows are not purged yet.

## 20. Decisions

| # | Topic | Status |
|---|---|---|
| 1 | Frontend stack | **Decided:** React + TypeScript + Vite (§17a) |
| 2 | Document format | **Decided:** self-contained HTML behind `DocumentRenderer`; other formats are new renderers (§4) |
| 3 | LLM vendor and model | **Open** until the assistant is built; vendor swappable behind `LLMClient` (§4). Also open: cost budget for model-backed evaluations |
| 4 | Identities | **Decided:** minimal login form with seeded users and opaque sessions; no email or registration (§5) |
| 5 | Itinerary item statuses | **Decided:** PRD minimum — adding an item selects it (§7) |
| 6 | Sharing | **Decided:** organizer grants viewer or editor by username; organizer membership locked; membership changes are versioned trip writes (§5) |
