---
paths:
  - "src/backend/**/*.py"
  - "src/provider_mock/**/*.py"
---
# Backend conventions

Full reference: [AGENTS.md](../../AGENTS.md).

## Patterns

- Routers are thin: Pydantic input, `Depends` for session and auth, one service or query call, error mapping
- Every trip-scoped route depends on `require_trip_role(min_role)` (it reads `trip_id` from the path); nonparticipants get 404
- Writes take `expected_version` and bump `trips.version` in the same transaction, with a `trip_events` row
- Domain errors: `AppError(ErrorCode.X, message, status_code)`; never return ad hoc dicts
- Async everywhere for I/O; `httpx.AsyncClient` with explicit timeouts
- One SQLAlchemy model per file under the module's `models/` package, re-exported from `models/__init__.py`. SQLAlchemy 2 typed models (`Mapped[...]`), `lazy="raise"` on relationships, explicit `selectinload`
- `Decimal` for money end to end; Pydantic serializes amounts as strings with two decimals
- Timestamps are timezone-aware (`timestamptz`, `datetime` with tzinfo); never naive datetimes
- Settings via pydantic-settings; read once, inject via dependency

## Do not

- Put business rules in routers or Pydantic validators beyond input shape
- Use `float` for money or `datetime.utcnow()`
- Use FastAPI `BackgroundTasks` or `asyncio.create_task` for work that must complete
- Call the provider outside `app.provider`, or call `/_control/*` from the application
- Import `provider_mock` from `app`, or `app` from `provider_mock`
- Hand-write migrations from scratch; generate with `make makemigration MSG='…'` and review
- Add a generic repository layer or a `utils.py` grab bag
