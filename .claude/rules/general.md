# General agent guidance

Before substantial changes, read [AGENTS.md](../../AGENTS.md), [docs/development-workflow.md](../../docs/development-workflow.md), and the PRD stories the change touches.

## Preserve existing choices

Do not replace FastAPI, SQLAlchemy, Alembic, the Postgres job queue, uv, Ruff, or the `src/` layout without a concrete technical problem. Raise the problem first.

## Scope

- Smallest correct diff; no unrelated edits
- **Less code is more.** No speculative abstractions or single-use helpers
- English for all code, identifiers, comments, docs, and UI copy
- Never edit `openAPI.json`, `prd.md`, or `candidate-guide.md`
- Never commit secrets or `.env`

## Quality

- Use `make <target>` or `./task.sh <target>` / `.\tasks.ps1 <target>`; see [quality-checks.md](quality-checks.md)
- Run `make check` for the layers you touched before reporting work as done
- Update `docs/architecture.md` when a decision, guarantee, or limitation changes
