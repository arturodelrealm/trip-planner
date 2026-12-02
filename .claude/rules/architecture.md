# Architecture (middle ground)

Full design: [docs/architecture.md](../../docs/architecture.md).

```text
router (Pydantic schemas)  →  service (writes) / queries (reads)  →  SQLAlchemy models
```

- **No repository layer.** Services and queries use the `AsyncSession` directly.
- A **service** function is one write intention (`add_item`, `request_booking`) and owns its transaction. A **query** function only reads.
- Pure calculations (totals, rounding, itinerary issues) live in `app/planning/` and take plain data, not sessions.
- Two shapes only when needed: Pydantic schemas ≠ SQLAlchemy models (always). Add a dataclass only at a real boundary (provider payloads, document snapshots).
- Only `app.provider` talks HTTP to the provider. Only `app.jobs` claims jobs. Only `app.mcp` defines MCP tools, and it imports queries only.
- Background work = a row in `jobs` written in the same transaction as the state change. No in-process fire-and-forget.
- External systems and interchangeable formats (provider, LLM, document renderer, document storage, clock) are `Protocol` interfaces with implementations selected from settings in one place and injected. Callers depend on the interface only; vendor types never leak. See "Extension points" in AGENTS.md.
- Module boundaries are enforced by import-linter (`make lint-imports`); fix the design, not the contract, when it fails.
