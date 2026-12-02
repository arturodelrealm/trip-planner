# Architecture

Status: **draft** — open decisions are listed at the end.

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
  MOCK <--> MDB[(SQLite volume)]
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

Enforced with `import-linter` in `make check`:

- Nothing under `app/` imports `provider_mock`.
- Only `app.provider` performs HTTP calls to the provider.
- `app.mcp` may import `*.queries`, never `*.service`.

## 5. Identity and authorization

- Test identities: seeded users (organizer, editor, viewer, outsider) with static bearer tokens from configuration. No login system.
- `trip_members(trip_id, user_id, role)` with `viewer < editor < organizer`. Higher roles inherit lower ones.
- **Participant** = any member of the trip, whatever the role. **Nonparticipant** = any authenticated user without a `trip_members` row for that trip, even if they belong to other trips.
- A single dependency, `require_trip_role(trip_id, min_role)`, is used by REST routes, the SSE endpoint, document downloads, and every MCP tool.
- Nonparticipants get **404**, not 403, so trip ids do not leak existence.
- The assistant calls `/mcp` with the **acting user's** token; a trip id alone grants nothing.

## 6. Data model

All money is `NUMERIC(12,2)` mapped to `Decimal`. All timestamps are `timestamptz`. UUID primary keys. Schema changes go through Alembic.

| Table | Key columns | Notes |
|---|---|---|
| `users` | id, name, token_hash | Test identities |
| `trips` | id, name, starts_on, ends_on, travelers, budget_amount, **version** | Aggregate root; `version` guards all trip and itinerary edits |
| `trip_destinations` | trip_id, position, name | One or more |
| `trip_members` | trip_id, user_id, role | Unique (trip_id, user_id) |
| `itinerary_items` | id, trip_id, **status** (`proposed`/`planned`), position, offer_id, category, quote_snapshot (jsonb), quoted_price, quote_revision, valid_until, starts_at, ends_at, quoted_at | The last quote the group saw; never treated as confirmed |
| `trip_events` | id (bigserial), trip_id, trip_version, kind, actor_id, payload, created_at | Append-only log; feeds SSE and conflict explanations |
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
2. **Itinerary item** (editor+). Stores the stable `offerId` and a **quote snapshot** (price, revision, `validUntil`, schedule, restrictions, `quoted_at`). Always shown as an estimate with its age, and as an expired estimate after `validUntil`.
   - `proposed`: a candidate the group is comparing. Listed separately; excluded from planned totals and schedule checks.
   - `planned`: the chosen option. Counted in totals, checked for conflicts, and **the only status that can be booked**.
   - **Refresh quote** calls `GET /offers/{offerId}`, replaces the snapshot, and bumps the trip version.
3. **Booking.** Exists only after an editor requests it for a planned item and confirms the **current** terms (section 10).

Quotes last minutes; group decisions take longer. The design therefore never assumes an offer is unchanged — booking always re-checks live. Formal voting is out of scope (not in the PRD; voting would be a write by viewers).

## 8. Concurrent editing (US-06)

- Every itinerary or trip mutation sends `expected_version`.
- In one transaction: `UPDATE trips SET version = version + 1 WHERE id = :id AND version = :expected`; if zero rows → **409 `VERSION_CONFLICT`** with the current trip and the `trip_events` since the client's version ("Ana removed the hotel at v12").
- The change, the version bump, and the `trip_events` row commit together. The client knows its change was saved only when it receives the new version.
- Coarse granularity (one version per trip) is a deliberate simplification: more conflicts, but no partial merges that could break consistency. Resolution is "reload, review what changed, reapply".

## 9. Search, freshness, and calculations (US-03, US-04, US-05)

### Search

- `POST /trips/{id}/search` → `search/` calls `POST /offers/search` per category (concurrently when several are requested) with explicit timeouts. Destination, dates, and travelers default to the trip's values.
- Result states: `complete`, `partial` (with supplier warnings), `empty`, `failed` (503/429/timeout, with `retryAfter` when given).
- Every result carries `searchedAt`, each offer `validUntil`; the UI labels them as estimates.
- A short cache (≈60 s, keyed by normalized request) absorbs repeated searches and rate limits. Cached responses show their age. Booking review always fetches `GET /offers/{id}` live.

### Calculations (`planning/`, pure functions)

- **Pricing lines.** One line per planned item with a price basis: `confirmed` (the booking's accepted price), `pending`/`unknown` (accepted price, shown as not yet confirmed), `estimate` (last quote), `expired estimate` (quote past `validUntil`).
- **Totals.** Confirmed total, outstanding estimates, projected total, budget remaining. Offer prices are already totals for the party and the whole stay or segment; nothing is multiplied by nights or travelers.
- **Rounding.** Provider amounts have exactly two decimals, so sums are exact. Derived values (for example per-traveler display) use `ROUND_HALF_UP` to cents and are display-only.
- **Itinerary issues.** Overlapping intervals among planned items (compared as instants, using offsets), items outside the trip dates, party size mismatch, expired quotes, missing categories (for example nights without accommodation), budget exceeded. These simplified rules are listed in the README.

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

- `POST /trips/{id}/documents` (editor+) snapshots the trip, planned itinerary, totals, and booking statuses at the current `trip_version`, in the same transaction that creates the `documents` row (`queued`) and its job. A repeated request for the same version returns the existing non-failed document.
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

- `jobs` table claimed with `SELECT … FOR UPDATE SKIP LOCKED`, with a lease (`locked_until`). A crashed worker's job becomes claimable again when its lease expires.
- Jobs are enqueued in the same transaction as the state change that requires them (transactional outbox): never a booking without its job, or a job without its booking.
- Handlers are idempotent: booking handlers rely on the provider's idempotency key, document handlers on the atomic-rename protocol.
- Exponential backoff with jitter; a maximum number of attempts per kind.

## 13. Status updates (SSE)

- `GET /trips/{id}/events` (viewer+) streams `{event_id, trip_version, kind, entity_id}` from `trip_events`, with `Last-Event-ID` resume.
- Events are **hints**. On (re)connect, the client refetches the trip snapshot over REST, so a missed event never leaves stale state.
- The worker writes `trip_events` rows too; `api` replicas read them (polling or `LISTEN/NOTIFY`), so updates work across processes.

## 14. Read-only MCP layer and assistant (US-11, US-12)

### MCP server

Official Python MCP SDK, streamable HTTP, at `/mcp` (internal), bearer-authenticated as the acting user.

| Tool | Returns |
|---|---|
| `list_trips` | Trips the user belongs to, with roles |
| `get_trip` | Trip, itinerary (proposed and planned), booking statuses, version |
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

Configuration: `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` from the environment (never committed). Without a key the application still starts; the assistant reports "not configured", while MCP tools and deterministic evaluations still work. A local model (for example via Ollama) can be configured as a free alternative, with weaker tool use.

Every turn logs, under one `correlation_id`: the message, each tool call with arguments and duration, provider `requestId`s, and token usage.

### Evaluations

- *Deterministic (CI, free):* tool permissions per role and for nonparticipants; the read-only tool list; search relevance on fixtures; assistant orchestration with a scripted fake LLM (tool errors are surfaced, an empty result produces "nothing found", loop limits hold).
- *Model-backed (opt-in, `make eval-llm`):* a scenario set (tight budget, no matches, supplier failure, conflicting dates). Graded by a deterministic **grounding check** (every price and offer id in the answer appears in that run's tool outputs) plus rubric checks. Setup and approximate cost are documented.

## 15. Provider integration

- Contract models generated from `openAPI.json` (`datamodel-code-generator`); the JSON file is never edited.
- `httpx.AsyncClient` with explicit connect/read timeouts. Safe reads retry with backoff and `Retry-After`; `POST /bookings` is retried **only** by the worker, with the same key and body.
- Every provider error keeps its `requestId` alongside our `correlation_id` for diagnostics.

## 16. Provider mock

- Separate FastAPI service with its own `pyproject.toml`, SQLite on a volume (survives restarts; reset is a deliberate control action).
- **Fixtures** in YAML: 3+ suppliers, all three categories, a few destinations and origins (documented), future travel dates.
- **Clock:** real time plus an offset settable through a control endpoint, so expiry scenarios are reproducible. Quotes get `validUntil = now + 15 min`; the revision is a hash of the terms, so it changes exactly when the contract says it does.
- **Idempotency:** unique (caller, key) with a canonical-JSON body hash; booking creation runs in a serialized transaction, so concurrent identical requests produce one booking. `clientReference` is unique per caller for the dataset's lifetime.
- **Pending bookings** resolve lazily on read once their fixture delay has passed (persisted), with no background thread.
- **Failure scenarios** are deterministic by data (one supplier always times out, a "flaky" offer changes price on the second fetch, an offer becomes unavailable, a booking stays pending and then fails) and switchable through `/_control/*` endpoints for tests and the demo. The application never calls `/_control`.
- **Lost response:** a scenario where the mock commits the booking and then drops the connection or delays past the client timeout, exercising `unknown` → reconcile.
- Conformance: Schemathesis against `openAPI.json`, plus behavior tests.

The mock is built to be **correct and small**: its value is the failure scenarios that let tests prove the application's guarantees.

## 17. Operations

- **Config** through environment variables (pydantic-settings) with a committed `.env.example`.
- **Logs** are structured JSON with `request_id` and `correlation_id`, propagated from request → job → provider call.
- **Health:** `/healthz` (liveness); `/readyz` checks the database and that migrations are at head.
- **Shutdown:** the API drains requests and closes SSE streams; the worker stops claiming jobs and finishes or abandons the current one (its lease expires).
- **Local run:** `docker compose up` (postgres, migrate step, api, worker, provider-mock, frontend), with seed data.
- **Proposed deployment:** the same images on a container platform, managed Postgres, and object storage for documents (the storage module has a single local implementation today; S3 is the documented swap).

## 18. Alternatives considered

| Choice | Alternative | Why not (for this scope) |
|---|---|---|
| Postgres job table | Celery + Redis | Enqueue would not be atomic with the state change; extra infrastructure |
| SSE + snapshot refetch | WebSockets | Updates are one-directional; SSE resumes with `Last-Event-ID` over plain HTTP |
| Optimistic trip version | Row locks / per-field merge / CRDT | Pessimistic locks do not fit long user edits; merging adds risk with no requirement for live co-editing |
| Monolith + worker | Microservices | No requirement is better served; more failure modes |
| Assistant via MCP over HTTP | In-process function calls | US-12 requires discovery through MCP; HTTP keeps the boundary real and authenticated |
| `proposed`/`planned` items | Voting | Not required; voting is a write by viewers and adds untested surface |

## 19. Known limitations

- Coarse per-trip versioning causes conflicts between unrelated edits.
- No cross-supplier rollback (out of scope); partial outcomes are reported per item.
- An `unknown` booking may remain unresolved while the provider is down; it is shown as such.
- A mock fixture reset makes the provider forget bookings the application still records.
- Destinations, categories, and travel rules are limited to the fixtures.

## 20. Open decisions

Current defaults in **bold**; confirm before bootstrapping.

1. **Frontend stack:** **React + Vite + TypeScript**, or server-rendered templates with HTMX.
2. **Document format:** **self-contained HTML**, or PDF (WeasyPrint in Docker).
3. **LLM provider and model** for the assistant, and the cost budget for model-backed evaluations.
4. **Test identities:** **static tokens with a user switcher in the UI**, or a minimal login form.
5. **Itinerary item statuses:** **`proposed`/`planned`**, or the PRD minimum (adding = planned).
