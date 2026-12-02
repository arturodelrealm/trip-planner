# Travel planning platform

A shared trip planner with provider search, itinerary editing, costs, simulated bookings, downloadable trip documents, and a read-only AI assistant that uses tools through MCP. Built for the take-home described in [candidate-guide.md](candidate-guide.md) and [prd.md](prd.md).

> **Status:** architecture and development harness are in place; application code is not bootstrapped yet.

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

## Tests and evaluations

| Command | What it proves |
|---|---|
| `make test` | Backend behavior against real Postgres and the real mock |
| `make test-mock` | Mock behavior (idempotency, expiry, persistence) |
| `make contract-test` | Mock responses conform to `openAPI.json` (Schemathesis) |
| `make eval` | Deterministic search and assistant evaluations (no model, free) |
| `make eval-llm` | Model-backed assistant evaluations (requires `LLM_API_KEY`; cost documented here once measured) |

## Development harness

AI agents follow [AGENTS.md](AGENTS.md) (loaded by Claude Code through [CLAUDE.md](CLAUDE.md)) and the path-scoped rules in [`.claude/rules/`](.claude/rules/). Work is planned and verified with the Planner → Generator → Evaluator loop in [`.claude/skills/`](.claude/skills/) and [`.claude/agents/`](.claude/agents/); plans and evaluator reports are committed under [`.apge/spec/`](.apge/spec/). Details: [docs/development-workflow.md](docs/development-workflow.md).

## Deployment

Proposed approach: the same container images on a container platform, managed PostgreSQL, and object storage for documents. See [architecture §17](docs/architecture.md#17-operations).

## Assumptions and limitations

See [architecture §19–20](docs/architecture.md#19-known-limitations) and [provider contract interpretations](docs/provider-contract.md#ambiguities-and-our-interpretation).
