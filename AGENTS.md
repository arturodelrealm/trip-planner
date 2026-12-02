# AGENTS.md — travel planning platform

Guidance for AI agents and contributors. **Read this file before making changes.**

| Document | Purpose |
|---|---|
| [candidate-guide.md](candidate-guide.md) | Assignment constraints, evaluation, deliverables (do not edit) |
| [prd.md](prd.md) | User stories and acceptance criteria — the product source of truth (do not edit) |
| [openAPI.json](openAPI.json) | External provider contract (**never edit**) |
| [docs/provider-contract.md](docs/provider-contract.md) | Readable contract summary and our interpretation of ambiguities |
| [docs/architecture.md](docs/architecture.md) | Components, data model, state machines, guarantees, limitations |
| [docs/development-workflow.md](docs/development-workflow.md) | Step-by-step workflow, APGE loop, quality checks |
| [docs/ai-usage.md](docs/ai-usage.md) | How AI is used and verified in this project |

Claude rules in [`.claude/rules/`](.claude/rules/) supplement this file. APGE skills live in [`.claude/skills/`](.claude/skills/) and agents in [`.claude/agents/`](.claude/agents/).

---

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (async, asyncpg), Alembic, Pydantic v2, PostgreSQL |
| Background work | Worker process using a Postgres job table (`FOR UPDATE SKIP LOCKED`) |
| Provider client | `httpx.AsyncClient`, models generated from `openAPI.json` |
| Provider mock | Separate FastAPI service, SQLite, YAML fixtures |
| MCP | Official Python MCP SDK, streamable HTTP, read-only tools |
| Frontend | React + TypeScript + Vite (pending confirmation, see architecture §20) |
| Quality | Ruff (lint + format), mypy, import-linter, pytest, Schemathesis |
| Dependencies | uv (`pyproject.toml` + `uv.lock` per Python project) |

Do not replace these without a concrete technical problem.

---

## Repository layout

```
.
├── openAPI.json  prd.md  candidate-guide.md    # supplied; unchanged
├── src/
│   ├── backend/          # FastAPI app (package `app`), Alembic, tests
│   ├── provider_mock/    # independent mock service (package `provider_mock`), tests
│   └── frontend/         # SPA
├── evals/                # assistant and search evaluations (deterministic + model-backed)
├── docs/                 # architecture, contract notes, workflow, AI usage
├── scripts/              # task runner internals
├── .apge/spec/           # APGE plans, backlogs, evaluator reports (committed)
├── .apge/logs/           # APGE run logs (gitignored)
└── .claude/              # rules, agents, skills
```

Backend package layout and module responsibilities: [architecture §4](docs/architecture.md#4-backend-modules). Match it; do not add new top-level directories.

---

## Non-negotiable invariants

Breaking any of these is a failed task, whatever else works. Details in [`.claude/rules/domain.md`](.claude/rules/domain.md).

1. `openAPI.json` is never edited. The application talks to the provider **only over HTTP** through `app.provider`; it never imports `provider_mock` or calls `/_control/*`.
2. Nothing is reported as saved, booked, or ready before it is. A booking is `confirmed` only on provider evidence; `unknown` never becomes `failed` without evidence.
3. A booking intent (with its `clientReference` and `Idempotency-Key`) is persisted **before** the provider is called. Retries reuse the same key and body.
4. Money is `Decimal` / `NUMERIC(12,2)`, USD only. Offer prices are totals; never multiply by nights or travelers.
5. Every entry point — REST, SSE, downloads, MCP tools — authorizes through `require_trip_role`. Nonparticipants get 404.
6. MCP tools are read-only. `app.mcp` imports `*.queries`, never `*.service`.
7. Work that must survive restarts is a persisted job enqueued in the same transaction as its state change — never `BackgroundTasks` or `asyncio.create_task`.
8. Trip and itinerary writes check `expected_version`; a mismatch is a 409, never a silent overwrite.
9. Documents render from their stored snapshot; `ready` only after the file is atomically written and hashed.

---

## Simplicity

**Less code is more.** Keep the implementation the smallest thing that is correct.

- No layer, helper, wrapper, or library for a single call site. No repository layer.
- No speculative features. Implement the current task.
- Prefer a plain function over a class hierarchy.
- Delete unused code.
- No narrating comments. Comment only non-obvious intent or constraints, stating the reason itself — never task ids, plan names, or spec section numbers.

---

## Backend conventions

| Layer | Responsibility |
|---|---|
| `router.py` | Parse input (Pydantic), resolve dependencies (auth, session), call a service or query, map domain errors to HTTP. No business rules. |
| `service.py` | Write use cases. One intention per function. Owns the transaction. |
| `queries.py` | Read-only functions. Used by routers and MCP tools. |
| `models.py` | SQLAlchemy models only. Relationships use `lazy="raise"`. |
| `schemas.py` | Pydantic request/response contracts. Not the same objects as models. |
| `app/planning/` | Pure calculation functions. No I/O. |

- Async end to end for I/O. Correctness under concurrency comes from the database (transactions, constraints, `FOR UPDATE`, version columns), not from async.
- Validation: shape in Pydantic schemas; business rules in services. Do not duplicate a rule in several places.
- Domain errors: raise `AppError(code, message, status)` with a stable code constant; routers or an exception handler map it to the API error shape.
- Statuses, roles, and error codes are `StrEnum` constants. Never compare to string literals.
- UUID primary keys. Booking and document rows are never deleted.
- Every schema change goes through an Alembic migration generated with `make makemigration MSG='…'` and then reviewed. Never hand-write a migration from scratch.
- Configuration from environment variables via pydantic-settings. No secrets in code; placeholders in `.env.example`.
- Structured logs carry `request_id` and `correlation_id`.

---

## Frontend conventions

- TypeScript strict; avoid `any`.
- Pages thin; state and flows in hooks; HTTP only in `services/`.
- The backend owns prices, totals, statuses, and permissions; the UI displays them.
- Always show freshness (`searchedAt`, `validUntil`) and distinguish estimate, pending, unknown, and confirmed.
- On SSE reconnect, refetch the snapshot; never rely on every event arriving.
- English UI copy. No i18n framework.

---

## Language

All code, identifiers, comments, commit messages, docs, and UI copy are in **English**.

---

## Quality checks

Target names in the [Makefile](Makefile) are the source of truth. Use `make <target>`; without `make`, use `./task.sh <target>` (Git Bash) or `.\tasks.ps1 <target>` (PowerShell). Checks run in Docker, so only Docker is required on the host.

```bash
make check          # format-check, lint, typecheck, lint-imports, tests (backend + mock), frontend checks
make test           # backend tests (needs the db service; started automatically)
make test-mock      # provider mock tests
make contract-test  # Schemathesis against the running mock
make eval           # deterministic search and assistant evaluations
make eval-llm       # model-backed evaluations (requires LLM_API_KEY; costs money)
```

Agents may run migrations against the **local Docker database** (`make migrate`). Never run commands against any other database.

---

## Agent checklist

Before reporting a change as done:

- [ ] Read this file, the relevant PRD stories, and the matching `.claude/rules/`
- [ ] The non-negotiable invariants above still hold
- [ ] Smallest correct diff; no speculative abstractions
- [ ] Tests cover the behavior that is expensive to break (see `.claude/rules/testing.md`), including failure paths
- [ ] Constants instead of magic strings; English everywhere
- [ ] Schema changes have a generated, reviewed Alembic migration
- [ ] No secrets committed; `.env.example` updated for new settings
- [ ] `make check` passes for the layers you touched
- [ ] `docs/architecture.md` updated if a decision, guarantee, or limitation changed
