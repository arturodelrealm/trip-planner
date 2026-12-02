---
paths:
  - "src/backend/app/**/models/**"
  - "src/backend/alembic/**"
---
# Database and migrations

- Every schema change: edit models → `make makemigration MSG='describe the change'` → review the generated file → `make migrate`
- Never hand-write a migration from scratch; editing a generated one after review is fine (for example partial indexes or data backfills)
- Agents may run `make migrate` against the local Docker database only; never against any other database
- Prefer additive migrations; flag destructive operations (drop column/table, type narrowing) in the change summary
- UUID primary keys; `NUMERIC(12,2)` for money; `timestamptz` for instants; `jsonb` for snapshots
- Integrity lives in the database: unique constraints (`client_reference`, `idempotency_key`, membership), a partial unique index for one active booking per item, foreign keys, check constraints for enums where practical
- Booking and document rows are never deleted
