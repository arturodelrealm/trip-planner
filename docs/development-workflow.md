# Development workflow

For AI agents and human contributors. Rules: [AGENTS.md](../AGENTS.md). Design: [architecture.md](architecture.md).

## Phases

1. **Architecture** — [architecture.md](architecture.md) records decisions, guarantees, and limitations. Change it when a decision changes.
2. **Plan** — the APGE planner turns PRD stories into epics and `TASK-X.Y` items under `.apge/spec/plans/`.
3. **Implement and verify** — for each task: generator implements, evaluator verifies, rework until PASS.
4. **Evidence** — tests, evaluations, and the demo script prove the guarantees; README and architecture document the limits.

## The APGE loop (Planner → Generator → Evaluator)

Roles live in [`.claude/skills/`](../.claude/skills/) and are wired as agents in [`.claude/agents/`](../.claude/agents/). They work in Claude Code; any agent that can read files can follow the skill instructions manually.

| Role | Writes | Never |
|---|---|---|
| Planner (`apge-planner`) | `.apge/spec/plans/{plan}/plan.md`, `epic-Z/backlog.md`, `status.md` rows | Application code |
| Generator (`apge-generator`) | Code, tests, docs for one task; optional `TASK-X.Y-notes.md` | Plan files, its own grade |
| Evaluator (`apge-evaluator`) | `TASK-X.Y-evaluator-report.md`, its `status.md` row | Application code |

Typical prompts in Claude Code:

```text
Use the apge-planner agent to create a plan for the whole PRD (slug: travel-platform).
Use the apge-generator agent for TASK-2.3 in plan-001-travel-platform.
Use the apge-evaluator agent to evaluate TASK-2.3 in plan-001-travel-platform.
```

Separation matters: the evaluator is a fresh context that runs the checks and tries to break the invariants, so the generator cannot grade its own work. Evaluator reports are committed under `.apge/spec/` as evidence of verification.

## Standard steps for any change

```text
1. Read AGENTS.md, the relevant PRD stories, and the matching .claude/rules/
2. Inspect existing code under src/; match its patterns
3. Identify the smallest correct change
4. Implement, with tests that would fail if the guarantee broke
5. Schema change → make makemigration MSG='…' → review → make migrate
6. make check
7. Review the diff (scope, secrets, unrelated edits)
8. Update docs/architecture.md if a decision, guarantee, or limitation changed
9. Report what changed, what was verified, and what remains
```

## Quality checks

Everything runs in Docker; the host needs only Docker (and `make`, optional).

| Area | Targets |
|---|---|
| Everything | `check` |
| Contract | `contract-unchanged` (checksum of `openAPI.json`) |
| Backend | `format-check`, `lint`, `typecheck`, `lint-imports`, `check-migrations`, `test` |
| Provider mock | `test-mock`, `contract-test` |
| Frontend | `lint-frontend`, `format-check-frontend`, `build-frontend`, `test-frontend` |
| Evaluations | `eval` (free), `eval-llm` (needs `LLM_API_KEY`, costs money) |

`make <target>`; without make: `./task.sh <target>` (Git Bash) or `.\tasks.ps1 <target>` (PowerShell). Layers not bootstrapped yet are skipped with a message.

## Bootstrapping a project

Generate scaffolding with its tool; do not hand-write it:

```bash
uv init --package --name backend src/backend          # then add FastAPI, SQLAlchemy, …
uv init --package --name provider_mock src/provider_mock
npm create vite@latest src/frontend -- --template react-ts
```

Each Python project configures Ruff and mypy in its `pyproject.toml`; the backend also holds the import-linter contracts. Add each service to `docker-compose.yml` when it is bootstrapped.

## Secrets

- `.env` is never committed; `.env.example` holds placeholders and demo values only.
- `LLM_API_KEY` is the only real secret; evaluators of the project bring their own.
