# Travel planning platform

A shared trip planner with provider search, itinerary editing, costs, simulated bookings, downloadable trip documents, and a read-only AI assistant that uses tools through MCP. Built for the take-home described in [candidate-guide.md](candidate-guide.md) and [prd.md](prd.md).

> **Status:** login and US-01 (create and return to a trip) are implemented end to end, backend and frontend. Sharing, search, itinerary, bookings, documents, the mock, and the assistant are not built yet.

## Documents

| | |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, data model, state machines, guarantees, alternatives, limitations |
| [docs/provider-contract.md](docs/provider-contract.md) | Readable summary of `openAPI.json` and interpretations of its ambiguities |
| [docs/development-workflow.md](docs/development-workflow.md) | Workflow, APGE loop, quality checks |
| [docs/ai-usage.md](docs/ai-usage.md) | How AI was used and verified |
| [openAPI.json](openAPI.json) | Supplied provider contract (unchanged; checked by `make contract-unchanged`) |

## Requirements

- Docker with Docker Compose v2
- Optional: `make`; otherwise use `./task.sh` (Git Bash) or `.\tasks.ps1` (PowerShell)
- Optional: an LLM API key for the assistant and model-backed evaluations

## Quick start

```bash
cp .env.example .env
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

The `migrate` service applies migrations and seeds demo data before the API starts. The frontend runs the Vite dev server and forwards `/api/*` to the API; change its host port with `FRONTEND_PORT`.

### Demo users

Local test identities created by the seed (`python -m app.seed`, idempotent). They are demo values, not secrets.

| Username | Password | Role on the demo trip |
|---|---|---|
| `organizer` | `organizer-demo` | Organizer |
| `editor` | `editor-demo` | Editor |
| `viewer` | `viewer-demo` | Viewer |
| `outsider` | `outsider-demo` | None (nonparticipant: gets 404) |

The seed also creates the demo trip "Lisbon team offsite" (Lisbon and Porto, 2030-06-10 to 2030-06-13, 3 travelers, 3000.00 USD) with the memberships above. Re-running the seed creates nothing new and restores missing memberships. Any user can create more trips and becomes their organizer. Sign in with `POST /auth/login`; send the returned token as `Authorization: Bearer <token>`.

### Sharing a trip

On the trip page, the organizer sees a members section with an add form. They type a username and choose viewer or editor access, can switch a member between viewer and editor, and can remove a member. Other members see the list only. For example, sign in as `organizer`, add `outsider` as a viewer to the demo trip, then sign in as `outsider`: the trip is now listed, and its member controls are hidden. The server enforces the same rules on every request: viewers and editors get 403 for membership changes, and a removed member gets 404 on their next request. The organizer's own membership cannot be changed, and there is no user directory, so you need to know the username. The full permission matrix is in [architecture §5](docs/architecture.md#permission-matrix).

## Tests and evaluations

| Command | What it proves |
|---|---|
| `make test` | Backend behavior against real Postgres and the real mock |
| `make test-mock` | Mock behavior (idempotency, expiry, persistence) |
| `make contract-test` | Mock responses conform to `openAPI.json` (Schemathesis) |
| `make eval` | Deterministic search and assistant evaluations (no model, free) |
| `make eval-llm` | Model-backed assistant evaluations (requires `LLM_API_KEY`; cost documented here once measured) |

## Development harness

AI agents follow [AGENTS.md](AGENTS.md) (loaded by Claude Code through [CLAUDE.md](CLAUDE.md)) and the path-scoped rules in [`.claude/rules/`](.claude/rules/). Work is researched and planned with the APGE researcher and planner, implemented directly, and verified by an independent evaluator (per story, and per task where the risk is high), using [`.claude/skills/`](.claude/skills/) and [`.claude/agents/`](.claude/agents/); plans and evaluator reports stay local under `.apge/` (gitignored) and are summarized in each PR. Details: [docs/development-workflow.md](docs/development-workflow.md).

## Deployment

Proposed approach: the same container images on a container platform, managed PostgreSQL, and object storage for documents. See [architecture §17](docs/architecture.md#17-operations).

## Assumptions and limitations

See [architecture §19–20](docs/architecture.md#19-known-limitations) and [provider contract interpretations](docs/provider-contract.md#ambiguities-and-our-interpretation).
