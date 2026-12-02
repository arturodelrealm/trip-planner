| Task | Title | Status | Notes |
|------|-------|--------|-------|
| TASK-1.1 | Trip schema and migration | PASS | 2026-12-02: all 6 AC pass (`./task.sh check` green, 33 tests; downgrade/upgrade round-trip OK). 3 LOW: `MoneyNumeric` vs spec name `MoneyColumn`; `TripRole.at_least` untested in isolation; no tests for destinations position uniqueness / event kind check. |
| TASK-1.2 | Create a trip (POST /trips) | — | not evaluated |
| TASK-1.3 | Read trips with authorization | — | not evaluated |
| TASK-1.4 | Seed a demo trip with roles | — | not evaluated |
| TASK-1.5 | Frontend bootstrap, compose, login | — | not evaluated |
| TASK-1.6 | Trips UI: list, create, detail | — | not evaluated |
