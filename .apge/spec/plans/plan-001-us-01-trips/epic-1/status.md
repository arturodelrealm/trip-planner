| Task | Title | Status | Notes |
|------|-------|--------|-------|
| TASK-1.1 | Trip schema and migration | PASS | 2026-12-02: all 6 AC pass (`./task.sh check` green, 33 tests; downgrade/upgrade round-trip OK). 3 LOW: `MoneyNumeric` vs spec name `MoneyColumn`; `TripRole.at_least` untested in isolation; no tests for destinations position uniqueness / event kind check. |
| TASK-1.2 | Create a trip (POST /trips) | PASS | 2026-12-02: all 6 AC pass (`./task.sh check` green, 52 tests). Probes: failure after flush leaves 0 rows; response matches DB (trigger probe). Money only via `app/core/money.py`; date rule only in `service.check_date_range`. 2 MED: read-back-from-DB not pinned by a test; post-commit read relies on identity-map GC (use `populate_existing`). 4 LOW: no atomicity test; event payload/timestamps unasserted; duplicated validation message; literal error codes in tests. |
| TASK-1.3 | Read trips with authorization | PASS | 2026-12-02 (re-eval after rework): all 8 AC pass (`./task.sh check` green, 71 tests). Previous HIGH (ordering test) and 2 LOW (duplicated 404, organizer cases) resolved. Authorization holds: nonmember and unknown trip share one code path and `trip_not_found()` body; 401 before lookup; nonmember-access and list-filter mutations caught. 1 LOW: dropping `name` from ORDER BY is caught only probabilistically (UUID tie-break). |
| TASK-1.4 | Seed a demo trip with roles | — | not evaluated |
| TASK-1.5 | Frontend bootstrap, compose, login | — | not evaluated |
| TASK-1.6 | Trips UI: list, create, detail | — | not evaluated |
