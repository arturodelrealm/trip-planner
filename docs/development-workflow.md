# Development workflow

For AI agents and human contributors. Rules: [AGENTS.md](../AGENTS.md). Design: [architecture.md](architecture.md).

## Phases

1. **Architecture** — [architecture.md](architecture.md) records decisions, guarantees, and limitations. Change it when a decision changes.
2. **Research** — the APGE researcher writes `research.md`: what the stories require, what the docs already decide, reusable code, open questions with recommendations, and risks. The operator answers the questions marked `needs decision`.
3. **Plan** — the APGE planner turns the research and the decisions into epics and `TASK-X.Y` items under `.apge/spec/plans/`. The operator approves the plan before any code is written.
4. **Implement** — the working agent implements each task directly from the backlog, with the tests that prove it, one commit per task.
5. **Verify** — an independent evaluator grades the work where the risk justifies its cost (see below); rework until PASS.
6. **Evidence** — tests, evaluations, and the demo script prove the guarantees; README and architecture document the limits.

## The APGE loop (Researcher → Planner → implementation → Evaluator)

Roles live in [`.claude/skills/`](../.claude/skills/) and are wired as agents in [`.claude/agents/`](../.claude/agents/). They work in Claude Code; any agent that can read files can follow the skill instructions manually.

| Role | Writes | Never |
|---|---|---|
| Researcher (`apge-researcher`) | `.apge/spec/plans/{plan}/research.md` | Plans, tasks, application code; decisions the docs leave open |
| Planner (`apge-planner`) | `.apge/spec/plans/{plan}/plan.md`, `epic-Z/backlog.md`, `status.md` rows | Application code |
| Implementer (the working session) | Code, tests, docs for one task; `TASK-X.Y-notes.md` only for deviations or non-obvious choices | Plan scope, its own grade |
| Evaluator (`apge-evaluator`) | `TASK-X.Y-evaluator-report.md`, its `status.md` row | Application code |

### What each role is worth

Measured on US-01 (six tasks):

- **Researcher: for every story.** Added after US-01, where the research happened in chat and the operator's answers were lost. Writing it down gives each decision a fixed place before planning, and a fresh read-only context keeps the working session's context for implementation.
- **Planner: always.** Fixing where each rule lives, what is deferred, and which test proves each acceptance criterion before writing code meant no design rework later.
- **Separate generator agent: not by default.** The session that holds the plan and the codebase context implements as well as a cold-started generator, without re-deriving that context. `apge-generator` stays available for delegating a self-contained task.
- **Independent evaluator: where it is expensive to be wrong.** A fresh context that tries to break the change found defects that passing tests hid: a test that could not detect the bug it named, a response not proven to come from the database, a token handoff no test covered, and 4xx retries that delayed a 404 by seconds. Each run costs roughly 45–75k tokens and 2–8 minutes; on low-risk tasks (seed data, configuration) it found only minor issues.

### When to run the evaluator

| Run it | Skip it (the checks and a self-review of the diff are enough) |
|---|---|
| Once per story or PR, over all its tasks, before the PR is opened | Seed and demo data, configuration, Docker and task-runner changes |
| Per task for bookings and reconciliation, jobs and leases, concurrency and `expected_version`, permissions and `require_trip_role`, documents, money totals, MCP tools | Documentation-only changes |
| Whenever a task changes a non-negotiable invariant in [AGENTS.md](../AGENTS.md) | Pure refactors with unchanged tests |

A task is PASS only after its evaluation (per task or per story). Fix MEDIUM findings before committing; record unfixed LOW findings in the task notes.

Typical prompts in Claude Code:

```text
Use the apge-researcher agent to research US-02 (slug: us-02-sharing). Show me the questions that need a decision.
Record my decisions in research.md, then use the apge-planner agent to plan US-02 from it. Show me the plan before writing code.
Implement TASK-2.1 from plan-002-us-02-sharing, then run ./task.sh check.
Use the apge-evaluator agent to evaluate TASK-2.1 in plan-002-us-02-sharing.
Use the apge-evaluator agent to evaluate all tasks of epic 1 in plan-002-us-02-sharing as one story.
```

Separation matters: the evaluator is a fresh context that runs the checks and tries to break the invariants, so the implementer never grades its own work. Plans and evaluator reports stay local under `.apge/` (gitignored); each PR description summarizes the plan, the evaluations, and what they found.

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

CI ([`.github/workflows/checks.yml`](../.github/workflows/checks.yml)) runs the same checks through `./task.sh` on every pull request and every push to `main`: Python static checks and `check-migrations`, backend tests and `eval`, mock tests and `contract-test`, and the frontend checks, each group in its own job. It needs no secrets; `eval-llm` never runs there. A PR is ready only when CI is green.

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
