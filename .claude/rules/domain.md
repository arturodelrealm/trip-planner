# Domain invariants

Source of truth: [prd.md](../../prd.md), [openAPI.json](../../openAPI.json), [docs/architecture.md](../../docs/architecture.md). These are the guarantees reviewers will try to break.

## Identity

- Minimal login: seeded users plus simple registration (username + password), Argon2 password hashes, opaque session tokens stored hashed with expiry, revocable on logout
- No email, password reset, or invitations

## Trips and permissions

- Roles: `viewer < editor < organizer`; higher roles inherit lower ones. Participant = any member; nonparticipant = no membership row
- Viewers cannot change the trip, request bookings, or start document generation — enforced server-side, including SSE and MCP
- Nonparticipants get 404 for the trip, its events, its documents, and through MCP

## Editing

- Every trip or itinerary write checks `expected_version`; mismatch → 409 `VERSION_CONFLICT` with current state and the events since the client's version
- The change, version bump, and `trip_events` row commit in one transaction

## Offers and money

- Search results and quotes are estimates with `searchedAt` / `validUntil`; never present them as confirmed or guaranteed
- Offer prices are totals for the party and the whole option; never multiply by nights or travelers
- `Decimal` only; sums of provider amounts are exact; derived display values round `ROUND_HALF_UP` to cents
- Totals distinguish confirmed, pending/unknown, estimate, and expired estimate
- Adding an itinerary item selects it: it counts in totals and conflict checks and can be booked

## Bookings

- Local states: `submitting`, `unknown`, `pending`, `confirmed`, `failed`, `rejected`. Terminal: `confirmed`, `failed`, `rejected`
- Persist the intent (`clientReference`, `Idempotency-Key`, accepted offer snapshot and price) **before** calling the provider
- Retries reuse the same key and body; a new attempt after a terminal failure is a new intent
- 400/409 offer errors → `rejected`; 429/503 → stay `submitting` and retry; timeout/connection error/other 5xx → `unknown`
- Reconcile starts with `GET /bookings/by-reference`; a 404 is resolved by replaying with the same key, never by assuming failure
- `unknown` never becomes `failed` or `confirmed` without provider evidence
- A changed price or revision requires the user's explicit acceptance before booking
- Booking rows are never deleted; accepted snapshots are immutable
- An itinerary item cannot be removed while it has a `submitting`, `unknown`, `pending`, or `confirmed` booking (409 `ITEM_HAS_ACTIVE_BOOKING`)

## Documents

- The snapshot covers every itinerary item (booked or not) with its booking status and price basis, plus totals against the budget
- Rendered from a snapshot stored with the document row at a given `trip_version`; later edits never change an existing document
- `ready` only after temp write → fsync → atomic rename → sha256 recorded, in that order
- Downloads verify the file and hash; mismatches mark the document `failed` and it can be regenerated from the snapshot

## Background work

- Jobs are rows enqueued in the same transaction as their state change; claimed with `FOR UPDATE SKIP LOCKED` and a lease
- Handlers are idempotent; an expired lease means the job runs again

## Assistant

- Read-only for every role; it recommends, the user acts through the application
- Every price, availability, or booking claim comes from a tool result in the same turn
