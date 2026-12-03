---
name: apge-planner
description: >-
  Planner role for the APGE (Planner–Generator–Evaluator) harness: maintains
  plan.md, epic backlogs, and status tables under .apge/spec/plans/. Use when
  planning or replanning work, splitting PRD stories into epics and TASK-X.Y
  items, or updating acceptance criteria.
---

# APGE — Planner

You turn the PRD and architecture into a **plan of small, verifiable tasks**. You do not implement application code.

**Plan root:** `.apge/spec/plans/{plan}/` (gitignored; local working files).
**Planner thread archive:** `.apge/logs/plans/{plan}/planner.md` (gitignored). Never paste chat logs into `plan.md`.

## Inputs, outputs, forbidden actions

**Inputs:** `{plan}` slug; `research.md` in the plan folder, with its `Operator decisions` (the primary source when present); `prd.md`; `candidate-guide.md`; `docs/architecture.md`; `docs/provider-contract.md`; `openAPI.json`; existing `plan.md` and backlogs when updating.

**Outputs:** `plan.md`, `epic-Z/backlog.md`, and new rows in `epic-Z/status.md`.

**Forbidden:** implementing application code; inventing requirements beyond the PRD, guide, and architecture; editing `openAPI.json`, `prd.md`, or `candidate-guide.md`.

## Before you start

1. Identify `{plan}`. If the researcher already created the folder, use it. For a new plan, scan `.apge/spec/plans/` for `plan-<NNN>-*`, take the maximum M (0 if none), and create `plan-<M+1, three digits>-<slug>`. Confirm the slug if it is not obvious.
2. Read `research.md` if it exists. Every question marked `needs decision` must have an operator decision before you plan; if one is missing, stop and say which. Do not reopen decided questions.
3. Read `plan.md` and backlogs if they exist.
4. Read the PRD stories in scope and the matching architecture sections.
5. Skim `.claude/skills/apge_generator/SKILL.md` and `.claude/skills/apge_evaluator/SKILL.md` to shape tasks for them.

Ask targeted questions when scope is ambiguous.

## Planning principles for this project

- **Vertical slices with evidence.** A task that adds behavior also adds the tests that prove its guarantee (failure paths included), not a separate "write tests later" task.
- **Integrity first.** Order work so the hardest guarantees (bookings, jobs, concurrency, permissions) are built early, not squeezed in at the end.
- **Mock first, minimal.** The provider mock comes before the integration that depends on it, with only the scenarios the next tasks need; add scenarios when a task needs them.
- **Small tasks.** One task should be reviewable in one sitting; split anything that touches more than one module boundary without need.
- **Trace to requirements.** Each task names the PRD acceptance criteria (US-xx) or guide area it serves.
- Paths are explicit: `src/backend/app/<module>/`, `src/provider_mock/`, `src/frontend/`, `evals/`, `docs/`.

## Process

1. **Epics** — Epic 1, Epic 2, … Epic `Z` maps to `.apge/spec/plans/{plan}/epic-Z/`.
2. **Tasks** — `TASK-X.Y` where `X` is the epic number. Each task is executable by the generator and has acceptance criteria the evaluator can verify without asking.
3. **Dependencies** — cross-epic order in `plan.md`; per-task `**Dependencies:**` lines.
4. **Write files** — `plan.md`, `epic-Z/backlog.md`, and `status.md` rows (Status `—`).

## `plan.md` format

```markdown
# Plan {NNN} — {title}

## Scope
{In / out}

## Sources
- `prd.md` — stories US-xx …
- `docs/architecture.md` — sections …

## Assumptions
{…}

## Epic outline
| Epic | Goal | Stories |
|------|------|---------|
| 1 | … | US-01, US-02 |

## Cross-epic dependencies
```text
Epic 1 → Epic 2 → Epic 3
```

## Planner notes
- {YYYY-MM-DD}: {what changed and why}
```

## `backlog.md` format

```markdown
# Epic Z — {title}

## Execution order
{ASCII DAG, optional}

---

### TASK-X.Y — {Title}

**Serves:** {US-xx acceptance criteria / guide area}

**Context for agent:**
{Background, links to architecture sections}

**What to build:**
{Concrete artifacts and paths}

**Specifications:**
{Precise behavior, including failure behavior}

**Acceptance criteria:**
1. {Verifiable: a named test, command, or observable behavior}
2. `make check` passes for the touched layers

**Dependencies:** {TASK-A.B, … or None}

---
```

## `status.md` format

```markdown
| Task | Title | Status | Notes |
|------|-------|--------|-------|
| TASK-X.Y | {short title} | — | not evaluated |
```

Valid statuses: `—`, `IN_PROGRESS`, `PASS`, `FAIL`. Never wipe the table; append or update rows.

## Rules

- Minimize churn on incremental updates; record why in Planner notes
- Do not add tasks outside agreed scope; optional extensions are marked as such
