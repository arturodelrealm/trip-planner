---
paths:
  - "src/backend/tests/**"
  - "src/provider_mock/tests/**"
  - "evals/**"
  - "src/frontend/**/*.test.ts"
  - "src/frontend/**/*.test.tsx"
---
# Testing conventions

The guide asks for evidence that guarantees hold — checks that detect real failures, not checks that only replay prepared mock responses. Coverage percentage is not the goal.

## Priorities

1. **Booking integrity:** idempotent retries, lost response → `unknown` → reconcile, concurrent requests for the same item, 429/503 retry, `OFFER_CHANGED` requires re-acceptance, worker crash mid-job
2. **Concurrent edits:** two writers with the same `expected_version`; exactly one wins, the other gets 409 with an explanation
3. **Permissions on every entry point:** REST, SSE, downloads, MCP tools — for viewer, editor, organizer, and nonparticipant
4. **Calculations:** totals by price basis, rounding, expired quotes, conflicts (pure unit tests)
5. **Documents:** snapshot immutability, interrupted generation, missing or corrupted files
6. **Search states:** complete, partial, empty, failed, rate limited
7. **Mock contract:** Schemathesis conformance plus idempotency and expiry behavior

## How

- Integration tests run against the real Postgres service and the real mock over HTTP. Use `respx` only for unit tests of the provider client
- Concurrency tests issue truly parallel requests (`asyncio.gather` over separate sessions/connections), not sequential calls
- Control time through the mock's clock control and an injectable application clock; never `sleep` to wait for expiry
- Failure scenarios come from mock fixtures or `/_control/*` in test setup only
- Each extension-point interface has one contract test suite, parametrized over every implementation (including test fakes)
- Name test modules after the behavior (`test_booking_reconciliation.py`); each test name states the guarantee it proves
