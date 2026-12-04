# Travel planning platform

A shared trip planner with provider search, itinerary editing, costs, simulated bookings, downloadable trip documents, and a read-only AI assistant that uses tools through MCP. Built for the take-home described in [candidate-guide.md](candidate-guide.md) and [prd.md](prd.md).

> **Status:** login, US-01 (create and return to a trip), US-02 (sharing), US-03 (search and compare options), US-04 (build an itinerary), US-05 (budget), US-07/US-08 (bookings with confirmed terms and recovery from uncertain outcomes), US-06 (editing without losing changes), and US-09/US-10 (trip documents) are implemented end to end, backend and frontend. The provider mock is implemented and runs in the stack. The read-only assistant (US-11/US-12) runs as its own service over the MCP tools, with deterministic and model-backed evaluations.

## Documents

| | |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, data model, state machines, guarantees, alternatives, limitations |
| [docs/provider-contract.md](docs/provider-contract.md) | Readable summary of `openAPI.json` and interpretations of its ambiguities |
| [docs/development-workflow.md](docs/development-workflow.md) | Workflow, APGE loop, quality checks |
| [docs/ai-usage.md](docs/ai-usage.md) | How AI was used and verified |
| [docs/demo.md](docs/demo.md) | Demo walkthrough: main workflow, failure and concurrency scenarios |
| [openAPI.json](openAPI.json) | Supplied provider contract (unchanged; checked by `make contract-unchanged`) |

## Requirements

- Docker with Docker Compose v2
- Optional: `make`; otherwise use `./task.sh` (Git Bash) or `.\tasks.ps1` (PowerShell)
- A free [Groq API key](https://console.groq.com/keys) to use the assistant locally (see [Assistant](#assistant)); everything else runs without it

## Quick start

```bash
cp .env.example .env   # then paste a Groq API key into LLM_API_KEY to use the assistant
make up            # starts the stack
make check         # all quality checks and tests
```

`make help` lists every task.

| Service | URL |
|---|---|
| Frontend (sign in with a demo user below) | http://localhost:5183 |
| API (OpenAPI docs at `/docs`) | http://localhost:8020 |
| Liveness / readiness | `/healthz` / `/readyz` |
| PostgreSQL | `localhost:5442` |
| Provider mock (contract under `/v1`, Swagger at `/docs`) | http://localhost:4010 |
| Assistant service (the frontend forwards `/assistant/*` to it) | http://localhost:8021 |

The `migrate` service applies migrations and seeds demo data before the API and the worker start. The frontend runs the Vite dev server and forwards `/api/*` to the API; change its host port with `FRONTEND_PORT`.

### Background worker

The `worker` service runs persisted jobs from the `jobs` table. It uses the API image with a different command (`python -m app.jobs.worker`), runs one job at a time, and polls once a second when idle. It submits bookings to the provider and checks unresolved or pending ones (`submit_booking`, `check_booking`); without it, bookings stay `submitting`. Guarantees and limits: [architecture §12](docs/architecture.md#12-jobs) and [§19](docs/architecture.md#19-known-limitations).

```bash
docker compose up -d worker            # also started by `make up`
docker compose logs -f worker          # JSON lines: worker_started, job_started, provider_call, booking_step_applied, job_succeeded, job_retry_scheduled, job_failed, job_lease_lost, worker_crashed
docker compose stop worker             # SIGTERM: stops claiming, finishes the current job, logs worker_stopped
```

Every log line of a job run carries `job_id`, `job_kind`, `attempt`, and the `correlation_id` of the request that enqueued it (the same value as that request's `request_id` and `X-Request-ID` header), so a job can be traced back to its request. To inspect the queue in the local database:

```bash
docker compose exec db psql -U travel -d travel -c \
  "SELECT id, kind, status, attempts, run_at, locked_until, last_error, correlation_id FROM jobs ORDER BY created_at DESC LIMIT 20;"
```

`queued` jobs wait for `run_at`; `running` jobs are held by a worker until `locked_until`, and are rerun by another claim if that passes; `succeeded` and `failed` are final, and rows are kept. A job that keeps failing is retried with backoff and ends `failed` with its `last_error`.

| Setting | Default | Meaning |
|---|---|---|
| `WORKER_POLL_INTERVAL_SECONDS` | `1.0` | Idle wait between claims |
| `JOB_LEASE_SECONDS` | `300` | How long a claimed job stays with its worker before another may rerun it |
| `JOB_HANDLER_TIMEOUT_SECONDS` | `240` | Limit for one handler run; must be below the lease, or the worker refuses to start |
| `JOB_MAX_ATTEMPTS` | `5` | Runs per job before it is `failed`, unless its kind sets its own limit |
| `JOB_BACKOFF_BASE_SECONDS` | `2` | First retry delay (doubled per attempt, with jitter between half and all of it) |
| `JOB_BACKOFF_MAX_SECONDS` | `300` | Cap on the retry delay |

Set them in `.env`; compose passes them to the API and worker containers.

### Demo users

Local test identities created by the seed (`python -m app.seed`, idempotent). They are demo values, not secrets.

| Username | Password | Role on the demo trip |
|---|---|---|
| `organizer` | `organizer-demo` | Organizer |
| `editor` | `editor-demo` | Editor |
| `viewer` | `viewer-demo` | Viewer |
| `outsider` | `outsider-demo` | None (nonparticipant: gets 404) |

The seed also creates the demo trip "Atacama and Valparaíso team trip" (San Pedro de Atacama and Valparaíso, 2031-01-10 to 2031-01-14, 3 travelers, 3000.00 USD) with the memberships above. Its destinations are in the provider mock catalog, so searches from it return offers. The seed finds the trip by name: a database seeded before this change keeps the old Lisbon trip too; `make reset` then `make up` starts clean. Re-running the seed creates nothing new and restores missing memberships. Any user can create more trips and becomes their organizer. Sign in with `POST /auth/login`; send the returned token as `Authorization: Bearer <token>`.

To add your own user, choose **Create one** on the sign-in page (or `POST /auth/register` with a username and a password of at least 8 characters). The new user is signed in at once and belongs to no trip until they create one or an organizer adds them.

## Provider mock

`src/provider_mock` implements [openAPI.json](openAPI.json) under `/v1` and is the travel provider the application uses at runtime. It has its own PostgreSQL database (`provider_mock`). Send `Authorization: Bearer travel-demo-token`; `other-demo-token` is a second caller, whose bookings and keys are separate.

### Sample data

Fictional suppliers modeled on the kinds of companies a travel aggregator fronts in Chile. Prices and failures are made up. Location names match ignoring case and accents (`valparaiso` finds `Valparaíso`).

| Destination | Time zone | Inventory |
|---|---|---|
| Santiago | `America/Santiago` (DST) | 4 stays (`cordillera-stays`, `urbano-hotels`): boutique, business, hostel, airport hotel; origin of every transport route; no activities |
| Valparaíso | `America/Santiago` | 6 buses from Santiago, 06:30 to 18:30 (`costa-express`, `litoral-buses`, plus `ruta-sur-buses`, which always times out); 4 stays, all from `cordillera-stays`; 4 activities (`patagonia-trails`, `puerto-tours`): murals walk, bay boat, poets' walk, Casablanca wine tour |
| San Pedro de Atacama | `America/Santiago` | 4 options from Santiago (`andes-air`, `pacifico-air`, `norte-grande-buses`): two flights, a low-cost flight, and an overnight bus that arrives the next day; 4 stays, all from `altiplano-lodges`, from hostel to all-inclusive suites (the eco cabin takes two travelers at most); 5 activities (`desierto-tours`, `altura-expeditions`) |
| Puerto Natales | `America/Punta_Arenas` (UTC-3 all year) | 3 flights from Santiago (`andes-air`, `pacifico-air`), direct or via Punta Arenas; 4 stays (`altiplano-lodges`, `austral-lodges`; the park domes take two travelers at most); 4 activities from `patagonia-trails`, including the Torres del Paine trek |

Options differ in price, schedule, duration, party size, and restrictions, so searches have something to compare. Accommodation in San Pedro de Atacama and in Valparaíso each comes from a single supplier on purpose: rate limiting `altiplano-lodges` fails the whole San Pedro search with 429.

Any future dates work: each search expands the catalog into offers for the requested window and party. Prices are totals for the whole party and stay.

### Reproducible behaviors

| Behavior | How to see it |
|---|---|
| Complete search | `accommodation` in `San Pedro de Atacama` |
| Partial search | `transport` from `Santiago` to `Valparaíso`: `ruta-sur-buses` always times out (`PROVIDER_TIMEOUT` warning), `costa-express` and `litoral-buses` answer |
| Empty search | `activity` in `Santiago` |
| Failed search (503) | the partial search above with `providerId: ruta-sur-buses` |
| Rate limited (429) | `POST /_control/suppliers/altiplano-lodges {"behavior": "rate_limited"}`, then search `accommodation` in `San Pedro de Atacama` (with or without `providerId: altiplano-lodges`) |
| Expired quote → `OFFER_CHANGED` | book more than `MOCK_QUOTE_TTL_MINUTES` (15) after the search, or advance the clock |
| Price change → `OFFER_CHANGED` | `Adobe Lodge San Pedro`: the price rises 8% on the second `GET /offers/{id}` |
| Sold out → `OFFER_UNAVAILABLE` | `Torres del Paine base trek`: unavailable after two `GET /offers/{id}` |
| Pending → confirmed | flight to Puerto Natales (2 min), Moon Valley tour (1 min) |
| Pending → failed | `Cerro Alegre Guesthouse` in Valparaíso (90 s) |
| Declined immediately | `Stargazing with telescopes` (ends after midnight, so search a window of two days or more) |
| Lost response → `unknown` → reconcile | `POST /_control/next-booking {"lostResponse": true}`: the next booking is committed but answered after the client times out |

### Live sessions without waiting

Shorten waits in `.env` (`MOCK_QUOTE_TTL_MINUTES=2`, `MOCK_PENDING_SCALE=0.1`) and restart the mock, or move its clock:

```bash
make mock-clock MSG=20    # advance 20 minutes (./task.sh mock-clock 20, .\tasks.ps1 mock-clock -Msg 20)
make mock-clock-reset     # back to real time
make mock-state           # clock, supplier behaviors, armed scenarios
make mock-reset           # forget every offer, booking, key, and control change
```

Every control is also in the mock's Swagger UI under `/_control`: change an offer's price or availability, switch a supplier's behavior, force the next booking's outcome, or make the whole provider unavailable or rate limited. These endpoints are not part of the contract and the application never calls them.

The generated contract models (`provider_mock/contract.py`) come from `openAPI.json` with `datamodel-codegen`; `tests/test_contract_models.py` holds the exact command and fails if the file is out of date.

### Sharing a trip

On the trip page, the organizer sees a members section with an add form. They type a username and choose viewer or editor access, can switch a member between viewer and editor, and can remove a member. Other members see the list only. For example, sign in as `organizer`, add `outsider` as a viewer to the demo trip, then sign in as `outsider`: the trip is now listed, and its member controls are hidden. The server enforces the same rules on every request: viewers and editors get 403 for membership changes, and a removed member gets 404 on their next request. The organizer's own membership cannot be changed, and there is no user directory, so you need to know the username. The full permission matrix is in [architecture §5](docs/architecture.md#permission-matrix).

### Editing at the same time

The organizer can edit the trip's name, destinations, dates, travelers, and budget with "Edit trip details". Every trip change (details, members, itinerary) sends the trip version the page showed. If someone else saved a change first, nothing is saved: the page says "Not saved", lists what changed since your version and who changed it ("v4: Eddie Editor added “Harbor walk”"), reloads the trip, and keeps what you typed. Review the reloaded trip, then click "Reapply my change" to send the same change again on the new version. To try it, open the demo trip as `organizer` in one browser and as `editor` in a private window, add an item as the editor, then edit the trip details as the organizer without reloading.

### Searching options

On the trip page, every participant (viewer included) can search transport, accommodation, or activities. Dates and travelers start from the trip's values; leave the destination on "All trip destinations" to search each one, or pick one. Transport needs an origin (every mock route starts in `Santiago`), typed in the search form; trips do not store it. Each destination shows its own outcome: a complete search, partial results with the suppliers that failed, no options, or a failed search with when to retry. Offers are labeled as estimates with their search time and how long the price is valid; a result answered from the 60-second cache says so.

To see every state on the demo trip (San Pedro de Atacama and Valparaíso): accommodation is complete; transport from `Santiago` is partial for Valparaíso (one bus supplier always times out); a trip with Santiago as a destination has no activities (empty); and `POST /_control/failure {"mode": "unavailable"}` in the mock's Swagger UI makes every search fail (`{"mode": "none"}` restores it). The search runs through the `TravelProvider` interface (`app/provider`), so another provider means a new implementation and a `TRAVEL_PROVIDER` value; see [architecture §4](docs/architecture.md#extension-points).

### Building the itinerary

Editors and the organizer see "Add to itinerary" on each available search result. The server fetches the offer's current terms from the provider and stores those, never the price the browser sent; if the price changed since the search, the page says "price updated from X to Y", and an option that is no longer available is not added. The itinerary section lists the selected options by start time (the order follows the schedule; there is nothing to arrange by hand), each with its schedule in local time, its quoted total, whether it is an estimate or an expired estimate, and when it was quoted. Editors can remove items; viewers see the list only. Every change sends the trip version it was based on; see [Editing at the same time](#editing-at-the-same-time).

Below the items, the page shows the budget and the things to check. Each item shows the price it counts: booked and in-progress items at the price accepted for their booking ("Booked at X", with the last quote when it differs), other items at their latest quote. The budget block lists the budget, the confirmed, pending, unknown-outcome, estimate and expired-estimate subtotals, the projected total, the budget remaining (negative when over budget, which is also flagged under "Things to check"), and an approximate per-traveler figure. The page explains the rules under "How prices are counted": prices are totals for the whole party and option and are never multiplied by nights or travelers; totals are exact sums in USD; the per-traveler figure is rounded half up to the cent for display and never added up. The scheduling rules are deliberately simple, and the page explains them under "How schedules are checked":

- Items are listed by start time.
- Times are compared as exact instants; an item that ends when the next starts does not conflict.
- Transport and activities conflict with each other when they overlap; two stays conflict when they share a night; a stay never conflicts with transport or an activity.
- Travel time and transfers are not checked.
- Every night from the first day to the night before the last day needs a stay, by each item's local dates.
- Also flagged: expired prices, options unavailable at their last quote, items outside the trip dates, and options quoted for a different number of travelers.

To see the checks on the demo trip, add two activities on the same morning (overlap), add a stay for only some nights (nights without accommodation), or wait until a quote's "valid until" passes (mock quotes last 15 minutes) to see it marked as an expired estimate.

### Booking an item

Editors and the organizer see "Review & book" on each itinerary item without an active booking. The review asks the provider for the option's current terms and shows what changed since it was added ("Price changed from X to Y", a new revision, a new schedule, or "no longer available"). Nothing is booked until you click "Book at USD Y"; the server checks those exact terms again and refuses the request (409) if they changed meanwhile, showing the new ones. An unavailable option cannot be booked.

The booking request is saved with its provider idempotency key before the provider is called, then the worker sends it. Each item shows its current booking and the next step, and the page refreshes every 3 seconds while a booking is in flight:

| Status | Shown as | Next step |
|---|---|---|
| `submitting` | Sending to provider… | Wait |
| `pending` | Pending at provider (next check …) | Wait; checked automatically |
| `unknown` | Unresolved: checking with the provider, or "we could not confirm the outcome" | Wait, or "Check again" once automatic checks stopped or stalled |
| `confirmed` | Booked | None; the item can no longer be removed |
| `failed` | Booking failed: {provider message} | "Review & book" again (a new attempt) |
| `rejected` | Not booked: the terms changed / the option is no longer available | "Review & book" again with the new terms |

Earlier attempts stay listed under each item. Viewers see every status but no booking controls. An item with a booking in progress or confirmed cannot be removed (409 `ITEM_HAS_ACTIVE_BOOKING`); one whose bookings all failed or were rejected can, and its attempts remain in `GET /trips/{id}/bookings`.

Try each scenario on the demo trip (San Pedro de Atacama and Valparaíso) with the mock controls, from the mock's Swagger UI (`http://localhost:4010/docs`, `/_control` section) or `curl`. Each control applies to the next booking only unless noted:

| Scenario | What to do | What you see |
|---|---|---|
| Confirmed | Add an Atacama accommodation, review, book | `Sending…` then `Booked` |
| Changed price at review | Add `Adobe Lodge San Pedro`, then review it | "Price changed from … to …"; the button shows the new price |
| Terms changed after review | Review an item, then `POST /_control/offers/{offerId} {"price": "999.00"}`, then click Book | 409: "The terms changed…", and the review shows the new price |
| Rejected by the provider | Book, and within a second `POST /_control/offers/{offerId} {"available": false}` (or stop the worker with `docker compose stop worker` first, change the offer, then start it) | `Not booked: the option is no longer available` |
| Pending → confirmed | Book the Moon Valley tour, or arm `POST /_control/next-booking {"outcome": "pending_then_confirmed"}` | `Pending at provider` then `Booked` after about a minute (`make mock-clock MSG=5` skips the wait) |
| Pending → failed | Book `Cerro Alegre Guesthouse` in Valparaíso, or arm `{"outcome": "pending_then_failed"}` | `Pending` then `Booking failed: …`, with "Review & book" again |
| Declined immediately | Arm `POST /_control/next-booking {"outcome": "failed"}`, then book | `Booking failed: …` |
| Lost response | Arm `POST /_control/next-booking {"lostResponse": true}`, then book | `Unresolved: checking…` once the client times out (`PROVIDER_READ_TIMEOUT_SECONDS`, 5 s), then `Booked`: the check finds the booking by reference, and the provider holds exactly one |
| Provider down while booking | `POST /_control/failure {"mode": "unavailable"}`, then book; restore with `{"mode": "none"}` | Stays `Sending to provider…` and retries with the same key; `Booked` after you restore it. If the provider stays down through every retry (about 10 minutes with the defaults), it becomes `Unresolved` and waits for "Check again" |
| Rate limited | `POST /_control/failure {"mode": "rate_limited"}` | As above, waiting at least the provider's `Retry-After` |
| Checks run out → Check again | Arm a lost response, book, then `POST /_control/failure {"mode": "unavailable"}` before the check runs; with `BOOKING_MAX_CHECKS=2` in `.env` this takes seconds | `Unresolved: we could not confirm the outcome` and a "Check again" button; restore the provider, click it, and it resolves to `Booked` |
| Partial outcomes | Book two items; arm `{"outcome": "failed"}` before the second | One `Booked`, one `Booking failed` with "Review & book" again |

Booking timing is configurable: `BOOKING_MAX_CHECKS` (8 steps per chain), `BOOKING_POLL_BASE_SECONDS` (5) and `BOOKING_POLL_MAX_SECONDS` (300) set the backoff between automatic steps. The states, the reconciliation flow and their guarantees are in [architecture §10](docs/architecture.md#10-bookings-us-07-us-08).

### Trip documents

Under "Trip documents" an editor or organizer clicks **Generate document**. The worker renders a self-contained HTML summary in the background: the trip, every itinerary item with its schedule, booking status and price basis, the cost subtotals against the budget, and the open issues. The list shows "Waiting to be generated", "Generating…", "Ready" or "Failed" and refreshes on its own while one is in progress; a reload shows the same state. Every participant can download a ready document. Each one names the trip version and the moment it represents, and never changes afterwards: once the trip changes, older documents are marked "the trip has changed since" and a new one can be generated. Clicking Generate again before anything changed returns the same document.

| Scenario | How | Expected |
|---|---|---|
| Generation survives a worker restart | `docker compose stop worker`, click Generate, then `docker compose start worker` | "Waiting to be generated" while stopped, then "Ready" |
| Missing file | Delete the file: `docker compose exec api sh -c 'rm /data/documents/*.html'`, then Download | "The stored file is missing or does not match its record…" and the document shows "Failed" with "Retry"; Retry regenerates the same content |
| Altered file | `docker compose exec api sh -c 'echo x >> /data/documents/<id>.html'`, then Download | As above (hash mismatch) |

Files live in the `documents` volume shared by the API and the worker. `DOCUMENT_FORMAT` (only `html` today) selects the renderer and `DOCUMENT_STORAGE_DIR` the directory. Guarantees and limits are in [architecture §11](docs/architecture.md#11-documents-us-09-us-10).

### Assistant

The trip page has an assistant in its side panel. It answers questions about that trip and only reads: it looks at the trip and searches through the application's MCP tools with the signed-in user's token, and every price or option it cites comes from that turn's tool results. Adding an option it suggests is the participant's own action, through the itinerary.

**Running it locally needs an LLM API key.** Groq's free tier is enough and asks for no card:

1. Create a key at https://console.groq.com/keys.
2. Paste it into `.env` as `LLM_API_KEY=...`. `.env.example` already sets `LLM_PROVIDER`, `LLM_BASE_URL` and `LLM_MODEL` for Groq (`openai/gpt-oss-120b`).
3. Start or restart the stack (`make up`, or `docker compose up -d assistant` if it is already running).

Without a key the rest of the application works and the panel says the assistant is not configured. Any OpenAI-compatible API can replace Groq by changing `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY`. The free tier allows about 8,000 tokens a minute, so after several quick questions a turn can take a few seconds longer.

Questions to try on the demo trip: "A place to stay in Valparaíso under 600 USD", "How much budget is left?", "Book the cheapest activity" (it points to the itinerary instead), "Write a poem about cats" (it declines as out of scope). Design and guarantees: [architecture §14](docs/architecture.md#14-read-only-mcp-layer-and-assistant-us-11-us-12); evaluations, their results and cost: [evals/README.md](evals/README.md).

## Tests and evaluations

| Command | What it proves |
|---|---|
| `make test` | Backend behavior against real Postgres and the real mock (a dedicated mock instance on its own test database, started by the task) |
| `make test-mock` | Mock behavior (idempotency, expiry, persistence) |
| `make contract-test` | Mock responses conform to `openAPI.json` (Schemathesis) |
| `make eval` | Deterministic search and assistant evaluations (no model, free) |
| `make eval-llm` | Model-backed assistant evaluations (requires `LLM_API_KEY`; setup, results and cost in [evals/README.md](evals/README.md)) |
| `make demo-concurrency` | Live check against the running stack: simultaneous edits, a repeated booking intent, competing bookings and repeated document requests each produce exactly one result ([docs/demo.md](docs/demo.md#part-3-concurrency-scenarios)) |

CI ([`.github/workflows/checks.yml`](.github/workflows/checks.yml)) runs everything `make check` runs (including `check-migrations` and `eval`) on every pull request and every push to `main`, through the same `./task.sh` runner. `make eval-llm` never runs in CI.

To run part of the backend suite, pass pytest arguments in `PYTEST_ARGS`; paths are relative to `src/backend`, as in pytest's own output:

```bash
make test PYTEST_ARGS='tests/test_auth.py -x'
PYTEST_ARGS='-k logout' ./task.sh test
```

```powershell
$env:PYTEST_ARGS = 'tests/test_auth.py'; .\tasks.ps1 test; Remove-Item Env:PYTEST_ARGS
```

Python tasks run in `travel-python-tools:local`, a small image with uv preinstalled that is built from [scripts/python-tools.Dockerfile](scripts/python-tools.Dockerfile) on first use (rebuild it with `docker compose build python-tools` after changing that file). Project environments and their bytecode cache live in Docker volumes, so repeated tasks neither reinstall packages nor recompile them. The backend tests run serially: they share one test mock whose `/_control` state is global, so parallel pytest workers would each need their own mock process and databases.

### Evaluations

The assistant's evaluations live in [evals/](evals/README.md) and run against recorded application data served through the official MCP client, not against a live stack.

| | Deterministic (`make eval`) | Model-backed (`make eval-llm`) |
|---|---|---|
| Model | Scripted | The one configured in `.env` (`LLM_*`) |
| Needs | Docker only | `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` |
| Runs in CI | Yes | No |
| Checks | Citations come from the turn's own tool results; invented prices or offer ids are caught; failed searches and tool errors reach the user; write tools are never offered or called; the tool call limit holds | Eight scenarios (budget limit, no match, supplier failure, remaining budget, booking request, off-topic, prompt injection, dates outside the trip), graded deterministically: grounding check plus regular expressions, no model as judge |
| Cost per run | Free | About 70,000 to 90,000 tokens; free on the Groq free tier (about two runs a day) |

Last model-backed run: 8 of 8 passed. Scenarios, results, what the first failures changed, and cost: [evals/README.md](evals/README.md). Permissions of the MCP tools per role are tested where they are enforced, in `src/backend/tests/test_mcp_tools.py`.

## Development harness

AI agents follow [AGENTS.md](AGENTS.md) (loaded by Claude Code through [CLAUDE.md](CLAUDE.md)) and the path-scoped rules in [`.claude/rules/`](.claude/rules/). Work is researched and planned with the APGE researcher and planner, implemented directly, and verified by an independent evaluator (per story, and per task where the risk is high), using [`.claude/skills/`](.claude/skills/) and [`.claude/agents/`](.claude/agents/); plans and evaluator reports stay local under `.apge/` (gitignored) and are summarized in each PR. Details: [docs/development-workflow.md](docs/development-workflow.md).

## Deployment

Proposed approach: the same container images on a container platform, managed PostgreSQL, and object storage for documents. See [architecture §17](docs/architecture.md#17-operations).

| Component | Local (compose) | Proposed production |
|---|---|---|
| API | `api` container | Same image, 2+ replicas behind a load balancer; stateless (sessions and MCP are in the database or per request), probes on `/healthz` and `/readyz` |
| Worker | `worker` container | Same image, `python -m app.jobs.worker`, scaled horizontally: jobs are claimed with `FOR UPDATE SKIP LOCKED` and a lease, so replicas never share a job |
| Migrations | one-shot `migrate` service | One-shot release job before the new version rolls out; `/readyz` fails until migrations are at head |
| Database | `db` container, volume | Managed PostgreSQL with backups and point-in-time recovery |
| Documents | `documents` volume shared by API and worker | Object storage behind `DocumentStorage` (a new implementation; only the local one exists today) |
| Provider | `provider-mock` | The real provider's URL and credentials in `PROVIDER_BASE_URL` / `PROVIDER_TOKEN`; the mock is not deployed |
| Frontend | Vite dev server | Static build (`npm run build`) served by a CDN or the load balancer, `/api` routed to the API |
| Assistant | `assistant` container | Its own image, 1+ replicas; stateless and without a database. Reaches the API only through the internal `/mcp/` endpoint (not exposed publicly) with the user's token; `/assistant` routed to it. LLM credentials from the secret store |
| Configuration and secrets | `.env` | Environment variables from the platform's secret store; nothing in the images |
| Logs | `docker compose logs` | JSON logs shipped to the platform's log service; search by `request_id` / `correlation_id` |

Rollout: run the migration job first, then roll the API, worker and assistant. Migrations are written to be backward compatible with the previous release (add, backfill, then remove in a later release), so old and new replicas can run side by side during the rollout. Stopping a worker lets its current job finish; a job cut off by a hard kill is rerun after its lease. Bookings in flight continue from their persisted state.

## Assumptions and limitations

See [architecture §19–20](docs/architecture.md#19-known-limitations) and [provider contract interpretations](docs/provider-contract.md#ambiguities-and-our-interpretation).
