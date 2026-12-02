## TASK-1.4 — Generator notes

### Non-obvious choices
- The demo trip is created through `trips.service.create_trip` with a `TripCreate`, so the seed gets the same validation, organizer membership, version, and `trip_created` event as the API. Editor and viewer memberships are inserted directly because membership management (US-02) does not exist yet.
- The trip is found by name among trips where `organizer` is the organizer, not by a fixed id, so a user-created trip with the same name under another organizer never blocks the seed.
- Verified against the local Docker database: the first `migrate` run printed "demo trip created or repaired", the second "already present".

### Known limitations
- If the organizer renames the demo trip (possible once US-06 adds editing), the next seed run creates a new demo trip. Acceptable for local demo data.

### Fixes after the PASS evaluation
- LOW-1: the seed finds the demo trip through the shared `trips.queries.list_trips` instead of its own join.
- LOW-2: the seed test compares every saved field of the demo trip.
- Not changed: LOW-3 (other-owner name clash) and LOW-4 (concurrent seed runs); the seed runs once from the `migrate` service.
