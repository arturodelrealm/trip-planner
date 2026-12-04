# AI usage

How AI was used to build this project and how its output was verified. Kept short on purpose; the conversation history is not included.

## Tools

| Tool | Use |
|---|---|
| Claude Code (desktop app), Claude Opus 5.5 | Design discussion, research, planning, implementation, review, documentation |
| Development harness in this repo | `AGENTS.md`, `.claude/rules/`, `.claude/agents/`, `.claude/skills/` (APGE roles), task runners, CI |
| GitHub Actions | The same checks as `make check` on every pull request |

The harness was adapted from the author's earlier project (same APGE structure and task-runner pattern), rewritten for this domain: the invariants in `.claude/rules/domain.md`, the provider-contract and MCP rules, and the checks below. No other AI tool or model was used. The application's own assistant uses a separately configured LLM (`LLM_PROVIDER`); it is not part of the development harness.

## How to use the harness

1. Install Claude Code and open the repository; `CLAUDE.md` loads `AGENTS.md` and the path-scoped rules load automatically.
2. For a story: research with the `apge-researcher` agent, answer its `needs decision` questions, plan with `apge-planner`, implement in the working session, and run `apge-evaluator` where the risk justifies it (prompts and criteria in [development-workflow.md](development-workflow.md)).
3. `make check` (or CI on the pull request) is the gate.

Other agents can use the same files: `AGENTS.md` is tool-agnostic and the skills are plain Markdown instructions.

## How the workflow evolved

The process was measured and adjusted as the project went on, not fixed up front:

| Stage | Change | Reason |
|---|---|---|
| US-01 | Full APGE loop: planner, generator agent, evaluator agent per task | Starting point |
| After US-01 | Added the researcher role | Research done in chat lost the operator's answers; `research.md` gives each decision a fixed place before planning |
| Later stories | The working session implements; the generator agent is optional | A cold-started generator re-derived context the session already had, at extra cost and time |
| Later stories | Evaluator per story, and per task only for risky areas (bookings, jobs, concurrency, permissions, documents, money, MCP) | Each run costs roughly 45–75k tokens and 2–8 minutes; on low-risk tasks it found only minor issues |
| After CI was added | CI on GitHub instead of waiting for the full local `make check` | The local run takes about 10 minutes; CI runs the same targets |
| Small fixes | Regression test run without and with the fix, then push and let CI do the rest | A three-line fix had taken far too long with full local rounds |
| Parallel work | Several stories in separate sessions and git worktrees, each with its own Compose project | Throughput; it also caused two of the mistakes below |

## What AI did and what was decided by hand

- **Architecture:** drafted with AI from the PRD, the contract and the guide; the author chose between the alternatives and approved [architecture.md](architecture.md) (modular monolith, Postgres job queue instead of a broker, per-trip versioning, stateless MCP mounted in the API, the extension-point interfaces).
- **Product decisions:** each story's open questions (what counts in totals, how conflicts are explained, what the mock simulates, which scheduling rules to check) were raised by the researcher with a recommendation and answered by the author before planning. Plans were approved before any code was written.
- **Implementation:** written by AI, one task at a time, following the plan and the rules; the author reviewed the diffs of the critical paths and asked for changes (for example, money and price helpers in shared modules from the start).
- **Tests:** written by AI alongside the code, against real Postgres and the real mock over HTTP. The author decided the priorities: concurrency, lost responses, permissions, and failure paths over coverage.
- **Documentation and demo:** drafted by AI from the code and checked by the author; the demo scenarios were run against the live stack (`make demo-concurrency` included).

## How output was verified

- Automated guards that do not depend on trusting the agent:
  - `contract-unchanged`: checksum of `openAPI.json`
  - import-linter: the app cannot import the mock; MCP code cannot import write services
  - type checking, lint, and migration drift checks (`check-migrations`)
- Behavior tests against real Postgres and the real mock over HTTP, including failure scenarios (lost responses, provider down, concurrency with real parallel transactions, permission matrices per role and for nonparticipants)
- Regression tests for fixed bugs are run once without the fix, to prove they detect the bug
- Independent evaluator passes (fresh context, runs the checks, tries to break invariants); reports kept locally in `.apge/` (gitignored) and summarized in each PR
- Manual runs of the main workflow and the failure scenarios in the live stack
- Manual review of the critical paths: transactions and locks, booking state transitions, permission checks, the MCP tool list

## Where AI was wrong

| Mistake | How it was caught | What changed |
|---|---|---|
| A test named after a bug could not actually detect it | Evaluator | Tests for bugs are now run without the fix first |
| A response was not proven to come from the database (it could have echoed the request) | Evaluator | Fixed before the PR |
| A token handoff had no test; 4xx provider errors were retried, delaying a 404 by seconds | Evaluator | Test added; 4xx answers are no longer retried |
| The worker never imported the itinerary models, so every booking job failed and bookings stayed `submitting`; the API and the tests load every model, which hid it | Running a booking in the live stack | The worker loads every model; a test starts the worker entry point in a fresh interpreter (#18) |
| A story's commit included another parallel session's unfinished documents module, without its migration | Review after the merge | Reverted in its own PR (#15); the documents work landed separately |
| Two parallel stories each added a migration on the same head | When the second story was merged | The later migration was rechained onto the first (#17) |
| A short UX remark was taken as an order: date selection was removed across the frontend, API and MCP, then reverted, without asking | The author | The agent now restates its interpretation and plan and waits for approval before changing code |

## Limits

- The amount of code produced in the available time did not allow a full read of it. The author verified behavior as a black box, through the main features, the tests, and the demo scenarios, and steered the implementation through the development guide (`AGENTS.md`, the rules, and the workflow) rather than reviewing every line.
- The frontend was reviewed less thoroughly than the backend; its tests cover the states that matter (conflicts, booking statuses, permissions), not every component.
- Mock fixtures and seed data were generated by AI and spot-checked, not reviewed line by line.
