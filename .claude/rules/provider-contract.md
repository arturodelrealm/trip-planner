---
paths:
  - "src/backend/app/provider/**"
  - "src/backend/app/bookings/**"
  - "src/backend/app/search/**"
  - "src/provider_mock/**"
---
# Provider contract

Summary and interpretations: [docs/provider-contract.md](../../docs/provider-contract.md). Source of truth: [openAPI.json](../../openAPI.json).

- `openAPI.json` is never edited. If it is ambiguous, record the interpretation in `docs/provider-contract.md`
- Contract models are generated from `openAPI.json`; do not hand-write duplicates
- The application uses only the five public operations. It never imports `provider_mock`, reads its database, or calls `/_control/*`
- Provider base URL and token come from settings
- Explicit timeouts on every call; safe reads may retry with backoff and `Retry-After`
- `POST /bookings` is called only by the booking job handler, always with the stored key and identical body
- Keep the provider `requestId` with our `correlation_id` on every error
- A missing response is not a rejection

## Mock-specific

- The mock implements the contract **behavior**, not just example payloads: idempotency, revisions, expiry, partial results, persistence across restarts
- Failure scenarios exist to let application tests prove guarantees; prefer deterministic fixtures, then `/_control/*` switches
- Keep the mock small; do not add features the contract does not describe
