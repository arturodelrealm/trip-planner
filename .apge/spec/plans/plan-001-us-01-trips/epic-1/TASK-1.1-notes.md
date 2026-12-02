## TASK-1.1 — Generator notes

### Deviations from spec
- The import-linter contract "app.trips.queries does not import app.trips.service" moved to TASK-1.2 (planner note recorded): import-linter fails on a module that does not exist yet.

### Non-obvious choices
- `app/core/db.py` naming convention for unique constraints changed from `column_0_name` to `column_0_N_name`, so composite constraints are named after all their columns (`uq_trip_members_trip_id_user_id` instead of `uq_trip_members_trip_id`). Existing single-column names are unchanged; `check-migrations` reports no drift.
- Role and event kind columns use non-native `sa.Enum(..., create_constraint=True)`: varchar plus a check constraint listing the `StrEnum` values, so a new value is a migration, not a Postgres `ALTER TYPE`.
- No ORM relationships yet; queries join explicitly. Nothing needs them, and adding them now would be speculative.
- `MIN_TRAVELERS`/`MAX_TRAVELERS` live in `app/trips/constants.py` so the check constraint and (in TASK-1.2) the Pydantic schema share one definition.
