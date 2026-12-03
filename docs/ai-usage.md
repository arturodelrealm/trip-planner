# AI usage

How AI was used to build this project and how its output was verified. Kept short on purpose; the conversation history is not included.

## Tools

| Tool | Use |
|---|---|
| Claude Code (desktop app), Claude Opus 5.5 | Design discussion, planning, implementation, review |
| Development harness in this repo | `AGENTS.md`, `.claude/rules/`, `.claude/agents/`, `.claude/skills/` (APGE loop), task runners |

The harness was adapted from the author's earlier project (same APGE structure and task-runner pattern), rewritten for this domain: the invariants in `.claude/rules/domain.md`, the provider-contract and MCP rules, and the checks below.

## How to use the harness

1. Install Claude Code and open the repository; `CLAUDE.md` loads `AGENTS.md` and the path-scoped rules load automatically.
2. Research with the `apge-researcher` agent, plan with `apge-planner`, implement one task at a time in the working session, verify with `apge-evaluator` (prompts in [development-workflow.md](development-workflow.md)).
3. `make check` is the gate every role runs.

Other agents can use the same files: `AGENTS.md` is tool-agnostic and the skills are plain Markdown instructions.

## What AI did and what was decided by hand

<!-- Fill in as the project progresses. -->

- Architecture: discussed with AI; final decisions and trade-offs chosen by the author (see `docs/architecture.md`).
- Implementation: …
- Tests and evaluations: …

## How output was verified

- Automated guards that do not depend on trusting the agent:
  - `contract-unchanged`: checksum of `openAPI.json`
  - import-linter: the app cannot import the mock; MCP code cannot import write services
  - type checking, lint, and migration drift checks
- Behavior tests against real Postgres and the real mock over HTTP, including failure scenarios (lost responses, concurrency, permission checks)
- Independent evaluator pass per task (fresh context, runs the checks, tries to break invariants); reports kept locally in `.apge/spec/plans/*/epic-*/` (gitignored) and summarized in each PR
- Manual review of the critical paths: transactions and locks, booking state transitions, permission checks, MCP tool list

## Where AI was wrong

<!-- Concrete examples and how they were caught. -->

- …

## Limits

<!-- Areas reviewed less thoroughly. -->

- …
