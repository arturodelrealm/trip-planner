# Provider contract notes

A readable summary of [`openAPI.json`](../openAPI.json) and the ambiguities we resolved. The JSON file is the source of truth and is **never edited**.

## Basics

- Base URL `http://localhost:{port}/v1`; configure it, do not hardcode the port.
- `Authorization: Bearer <token>`. The token identifies the **caller**; bookings, references, and idempotency keys are scoped to it.
- USD only. Amounts are strings with exactly two decimals (`"420.00"`).
- An offer price is the **total** for all travelers and the whole stay, segment, or activity. Never multiply it.
- One provider fronts several logical **suppliers**; each can fail independently during search.
- No payments, cancellation, refunds, or callbacks: the client always polls.

## Operations

| Operation | Purpose | Key rules |
|---|---|---|
| `POST /offers/search` | Search one category | Inclusive destination-local date window; `origin` required for transport; case-insensitive matching; unknown `providerId` → 400. Complete: 200 `partial=false`. Some suppliers failed: 200 `partial=true` + one warning each. No matches: 200 with empty `offers`. All failed: 503 (429 for a rate-limited single-supplier query). Holds no inventory, guarantees no price. |
| `GET /offers/{offerId}` | Current terms | Refreshes an expired quote with a new `revision` and future `validUntil` when still quotable; may return `available=false`. `revision` changes with price, availability, schedule, party size, or validity. Holds nothing. |
| `POST /bookings` | Create a booking | Requires `Idempotency-Key`. Order: (1) existing key + same body → 200 with the current booking, even if the quote changed; same key + different body → 409 `IDEMPOTENCY_CONFLICT`. (2) New key + used `clientReference` → 409 `REFERENCE_CONFLICT`. (3) Atomic check of revision, price, validity → 409 `OFFER_CHANGED`; availability → 409 `OFFER_UNAVAILABLE`. (4) Accepted → 201 with `pending`, `confirmed`, or `failed`. |
| `GET /bookings/by-reference/{clientReference}` | Reconcile | Includes pending records. 404 means "no visible accepted record now"; an in-flight create may still appear. |
| `GET /bookings/{bookingId}` | Poll a known booking | Visible only to the creating caller; 404 otherwise. |

## Booking guarantees

- Concurrent identical requests create exactly one booking.
- 400, 401, 429, and 503 never create a booking.
- A timeout or missing response is **not** proof of rejection.
- `pending` → `confirmed` or `failed`; terminal outcomes never reverse. A failed accepted request replays as failed.
- Accepted offer snapshots and totals are immutable.
- Accepted bookings survive transport failures and provider restarts; only a deliberate fixture reset clears them.
- Idempotency keys are retained at least seven days; `clientReference` is unique for the dataset's lifetime.
- `unknown` is never a provider status; it is the client's own uncertainty.

## Errors

Shape: `{code, message, requestId, details?}`. Never depend on undocumented `details` fields.

| HTTP | Codes |
|---|---|
| 400 | `BAD_REQUEST` |
| 401 | `UNAUTHORIZED` |
| 404 | `NOT_FOUND` |
| 409 | `OFFER_CHANGED`, `OFFER_UNAVAILABLE`, `IDEMPOTENCY_CONFLICT`, `REFERENCE_CONFLICT` |
| 429 | `RATE_LIMITED` (+ `Retry-After` seconds) |
| 503 | `PROVIDER_UNAVAILABLE` |

Search warnings per supplier: `PROVIDER_UNAVAILABLE`, `PROVIDER_TIMEOUT`, `RATE_LIMITED`.

## Mock obligations

- Data for all three categories and enough suppliers to show partial results.
- Future fixture dates or a documented controllable clock, so expiry is reproducible.
- Bookings, references, and keys persist across restarts.
- Control endpoints may exist outside the contract; the application never uses them.

## Ambiguities and our interpretation

| Ambiguity | Interpretation |
|---|---|
| "Returned options must fit the requested party" | `offer.travelers == travelers` |
| "Fit the date window" | The offer's local start date and local end date both fall within `[startsOn, endsOn]` |
| Booking-level supplier failures have no supplier id | Treated as provider-level: 503, or `pending` → `failed` with `failure.code` |
| `failure.code` is a free string | Displayed as-is with its message; not used for control flow |
| 404 on `by-reference` | Not proof of absence; resolved by replaying with the same key and body |
| Replay after the seven-day key retention | Reconciliation starts with `by-reference`; a reused `clientReference` returns `REFERENCE_CONFLICT`, never a duplicate |
| Fixture reset | Deliberate mock action only; the application keeps its records and shows them as unresolved |
| "Queries all configured suppliers supporting the category" | A supplier is queried only where it has inventory for the route or destination; a failing supplier does not make unrelated searches partial |
| Order of availability and revision checks on `POST /bookings` | Availability first: an unavailable offer returns `OFFER_UNAVAILABLE` even though its revision also changed, because accepting new terms would not help |
| Optional request properties sent as `null` | Rejected with 400; the contract types them as strings |
| Schema-valid but semantically invalid search (`endsOn` before `startsOn`, unknown `providerId`) | 400 `BAD_REQUEST`, as the operation describes |
| "Case-insensitive matching" of location names | Accents are ignored as well (`Valparaiso` finds `Valparaíso`), a superset of what the contract requires |
| Text containing NUL characters | 400 `BAD_REQUEST`; such identifiers can never match a stored record |
| `Retry-After` format | The contract sends seconds. Our client keeps a non-negative integer and treats any other value (absent, an HTTP date, text) as no hint |
| Search 400 | The application validates requests before calling, so a 400 means our bug or an input we did not anticipate: reported as a `failed` search group and logged, never as an empty result |
| Retrying a failed search | Not done automatically: 429 and 503 are shown as a `failed` search with `retry_after`; the user decides when to search again |
| Transport origin | Trips store none; the application's search request carries an optional `origin`, required for transport |
| `POST /bookings` answers that are neither documented outcomes nor proof of rejection (timeout, transport error, 5xx other than 503, an unexpected status, an unreadable 200/201) | The outcome is unknown: the booking becomes `unknown` and is reconciled. Only 400, 404, 409 `OFFER_CHANGED` / `OFFER_UNAVAILABLE`, 429 and 503 prove nothing was created |
| 404 on `POST /bookings` (unknown offer) | Not listed for the operation; treated as proof that nothing was created (`rejected`, `failure_code=OFFER_NOT_FOUND`) |
| 503 `Retry-After` | The contract documents it only for 429; we honor it on 503 too when present. The mock's 503 sends none, so the booking backoff applies |
| 401 | A configuration error, never a booking outcome: the job is retried by the queue and the booking keeps its status |
| 404 on `GET /bookings/{id}` for a booking we created | Proves nothing (only a fixture reset can cause it); the booking keeps its status and checks continue |
| Mock: replay while the whole provider is failing | The mock checks its failure mode before resolving the key, so a replay during an outage gets 503, not the stored booking; reconciliation simply tries again later |
| Mock: how to produce `unknown` | Its timing-out supplier answers `POST /bookings` with an immediate 503, so a lost response (`/_control/next-booking {"lostResponse": true}`) with a client read timeout below `MOCK_LOST_RESPONSE_DELAY_SECONDS` is the way to exercise `unknown` |
