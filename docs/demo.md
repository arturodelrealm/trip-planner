# Demo walkthrough

A script for a live demo: the main workflow first, then failure and concurrency scenarios. Each step says what to do and what to point out. The full list of reproducible mock behaviors is in the [README](../README.md#reproducible-behaviors).

## Setup (before the demo)

1. Start clean so the demo trip has no leftovers:

   ```bash
   make reset && make up
   ```

2. Shorten the waits in `.env`, then restart the mock and worker (`docker compose up -d provider-mock worker`):

   ```dotenv
   MOCK_PENDING_SCALE=0.1      # pending bookings resolve in seconds
   BOOKING_MAX_CHECKS=2        # "Check again" appears quickly in the reconcile scenario
   ```

3. Open these windows:

   | Window | URL | Signed in as |
   |---|---|---|
   | Browser A | http://localhost:5183 | `organizer` / `organizer-demo` |
   | Browser B (private window) | http://localhost:5183 | `editor` / `editor-demo` |
   | Mock controls | http://localhost:4010/docs, section `/_control` | — |
   | Terminal | `docker compose logs -f api worker` | — |

## Part 1: main workflow (about 10 minutes)

| # | Do | Point out |
|---|---|---|
| 1 | Browser A: open "Atacama and Valparaíso team trip" | Trips persist; the page shows the trip version |
| 2 | Open the Members tab (editor and viewer are members; `outsider` is not) | Only the organizer manages members; the server enforces it, not the UI |
| 3 | On the Search options tab, search accommodation, all destinations | Each destination has its own outcome; offers say "estimate", searched at, valid until |
| 4 | Search again within 60 s | "Answered from cache" with the original search time: never presented as fresh |
| 5 | Search transport from `Santiago` | Valparaíso is partial: one supplier timed out, the others answered |
| 6 | Add a stay in San Pedro, the Moon Valley tour, and a bus to Valparaíso | The server stores the provider's terms, not the browser's price |
| 7 | Open the Itinerary & budget tab: the budget and "Things to check" | Totals are exact sums of party totals, never multiplied by nights or travelers; nights without a stay are flagged |
| 8 | Review & book the Moon Valley tour, then Book | Request saved before the provider call; "Sending…" → "Pending at provider" → "Booked" |
| 9 | On the Documents tab, generate a document, then download it | Rendered by the worker from a snapshot; names the trip version; the file is hashed |
| 10 | Remove the bus (it has no booking), then look at the document list | The old document is marked "the trip has changed since"; it never changes |
| 11 | Sign in as `viewer` | Sees everything, no edit, booking, or generate controls; the API returns 403 if called directly |
| 12 | Sign in as `outsider` and open the trip URL | 404, the same as a trip that does not exist |

## Part 2: failure scenarios

Pick the ones that fit the time. Each scenario lists its preparation, the steps, what you should see, and how to put things back.

### How to drive the provider mock

Failures are triggered through the mock's control endpoints (`/_control/*`). They are not part of the provider contract and the application never calls them; they stand in for "the real provider is having a bad day". There are two ways to call them:

- **Swagger UI:** open http://localhost:4010/docs, expand the `/_control` section, pick the endpoint, click "Try it out", paste the JSON body, and click "Execute".
- **Terminal:** send the same request with `curl` (in PowerShell write `curl.exe`, because `curl` is an alias there):

  ```bash
  curl.exe -X POST http://localhost:4010/_control/failure -H "Content-Type: application/json" -d '{"mode": "unavailable"}'
  ```

Every control answers with the mock's current state. Useful commands:

```bash
make mock-state        # what is armed right now: failure mode, supplier behaviors, next booking
make mock-clock MSG=20 # move the mock's clock 20 minutes forward (quotes expire, pending bookings resolve)
make mock-clock-reset  # back to real time
```

Restore normal behavior after each scenario, or the next one starts with a failure still armed:

```bash
curl.exe -X POST http://localhost:4010/_control/failure -H "Content-Type: application/json" -d '{"mode": "none"}'
```

(Use your `MOCK_PORT` instead of 4010 if you changed it in `.env`.)

**Finding an offer id.** The UI does not show offer ids. To get the ids of the items on the itinerary, newest first:

```bash
docker compose exec db psql -U travel -d travel -c "SELECT offer_id, quote_snapshot->>'title' AS title, quoted_price FROM itinerary_items ORDER BY quoted_at DESC LIMIT 5;"
```

**Following what happens.** Keep `docker compose logs -f api worker` open. Every log line is JSON; `provider_call` lines show each request to the provider, and booking lines show each state change.

### Search failures

**A. Provider down during search**

1. `POST /_control/failure` with `{"mode": "unavailable"}`.
2. In the UI, search accommodation for all destinations.
3. Expected: each destination shows a failed search with the reason and when to retry. The page never shows an empty list as if there were no options.
4. Restore with `{"mode": "none"}` and search again: results come back.

Point out: a failure is data, reported per destination; nothing is swallowed into "no results". Failures are never cached.

**B. One supplier rate limited**

1. `POST /_control/suppliers/altiplano-lodges` with `{"behavior": "rate_limited"}`.
2. Search accommodation in San Pedro de Atacama.
3. Expected: San Pedro fails with "rate limited" and a retry time (all its stays come from that supplier); Valparaíso still answers.
4. Restore with `DELETE /_control/suppliers/altiplano-lodges` (or `{"behavior": "normal"}`).

**C. Partial search** (always on, nothing to arm): search transport from `Santiago`. Valparaíso shows offers plus a warning that `ruta-sur-buses` timed out.

### Booking failures

Before each booking scenario, add the item to the itinerary as `organizer` or `editor`. "Book" means: click "Review & book" on the item, then "Book at USD …".

**D. Price changed before booking** (built into the data)

1. Search accommodation in San Pedro and add `Adobe Lodge San Pedro`.
2. Click "Review & book".
3. Expected: "Price changed from X to Y" (8% higher) and the button shows the new price. Nothing is booked until you click it.

Point out: the user always accepts the exact terms that are booked.

**E. Terms changed after the review**

1. Add any stay, click "Review & book", and stop at the review (do not click Book yet).
2. Find the item's offer id (query above) and change its price: `POST /_control/offers/{offerId}` with `{"price": "999.00"}`.
3. Click "Book at USD …".
4. Expected: refused with "The terms changed…", and the review shows 999.00. Accept the new price to book it.

Point out: the server checks the live terms again at submit time, so a stale review cannot book.

**F. Option sold out while booking**

1. Stop the worker so the booking waits: `docker compose stop worker`.
2. Book an item: it shows "Sending to provider…".
3. Mark the offer unavailable: `POST /_control/offers/{offerId}` with `{"available": false}`.
4. `docker compose start worker`.
5. Expected: "Not booked: the option is no longer available" and "Review & book" again.

**G. Lost response → unknown → reconcile** (the key scenario)

1. Arm it: `POST /_control/next-booking` with `{"lostResponse": true}`. The mock will create the booking but answer after the client has given up (5 s timeout).
2. Book any item.
3. Expected, in order: "Sending to provider…", then "Unresolved: checking with the provider" once the timeout passes, then "Booked" a few seconds later.
4. In the logs, find the booking's `correlation_id`: the same id appears on the `create_booking` call that timed out and on the `get_booking_by_reference` call that found the booking.

Point out: the timeout did not mark the booking failed. The application asked the provider by its own reference, found the booking, and the provider holds exactly one, because the retry reuses the same idempotency key.

**H. Provider down while booking**

1. `POST /_control/failure` with `{"mode": "unavailable"}`.
2. Book an item. Expected: it stays "Sending to provider…"; the logs show `create_booking` answered 503 and the next `submit_booking` step scheduled with a growing delay.
3. Restore with `{"mode": "none"}`. Expected: "Booked" at the next retry.

With `BOOKING_MAX_CHECKS=2` from the Setup, restore within a few seconds; otherwise the retries run out and the booking turns "Unresolved" (scenario I).

Point out: every retry sends the same idempotency key and body, so no duplicate is possible. With `{"mode": "rate_limited"}` the behavior is the same, and the retries wait at least the provider's `Retry-After`.

**I. Automatic checks run out → Check again**

Needs `BOOKING_MAX_CHECKS=2` in `.env` (see Setup) so it takes seconds instead of minutes.

1. Arm a lost response (scenario G, step 1) and book.
2. As soon as the item shows "Unresolved", make the provider unavailable: `{"mode": "unavailable"}`.
3. Expected: after two failed checks, "We could not confirm the outcome" and a "Check again" button. The booking is still not marked failed.
4. Restore with `{"mode": "none"}` and click "Check again". Expected: "Booked".

**J. Pending → confirmed / pending → failed** (built into the data)

- Book the Moon Valley tour (San Pedro activity): "Pending at provider", then "Booked".
- Book `Cerro Alegre Guesthouse` (Valparaíso stay): "Pending", then "Booking failed: …" with "Review & book" again. The failed attempt stays listed under the item.
- To force it on any item instead: `POST /_control/next-booking` with `{"outcome": "pending_then_confirmed"}`, `{"outcome": "pending_then_failed"}`, or `{"outcome": "failed"}` (declined immediately).
- With `MOCK_PENDING_SCALE=0.1` the wait is seconds; otherwise `make mock-clock MSG=5` skips it.

### Background work and documents

**K. Worker stopped during document generation**

1. `docker compose stop worker`.
2. Click "Generate document". Expected: "Waiting to be generated", also after a page reload.
3. `docker compose start worker`. Expected: "Ready" within seconds.

Point out: the request was saved as a job row in the same transaction; nothing lived only in memory.

**L. Altered or missing document file**

1. Generate a document and wait for "Ready".
2. Find its file, newest first: `docker compose exec api sh -c 'ls -t /data/documents | head -3'`.
3. Alter it: `docker compose exec api sh -c 'echo x >> /data/documents/<file>.html'` (or delete it with `rm`).
4. Click Download. Expected: "The stored file is missing or does not match its record…", and the document shows "Failed" with "Retry".
5. Click Retry. Expected: "Ready" again, rendered from the same stored snapshot.

**M. Restart everything**

1. `docker compose restart api worker` (or `make down` then `make up`; never `make reset`, which deletes the volumes).
2. Reload the page. Expected: the same trip, items, bookings, and documents. A booking that was in flight continues where it was.

### Tracing a failure

1. In the browser's dev tools (Network tab), open the failed request and copy its `X-Request-ID` response header.
2. Search the logs for it:

   ```bash
   docker compose logs api worker | grep <request-id>
   ```

   ```powershell
   docker compose logs api worker | Select-String <request-id>
   ```

3. You see the request, the jobs it enqueued, and every provider call they made, all with that id as `correlation_id`. Provider errors also carry the provider's own `request_id`.

## Part 3: concurrency scenarios

| Scenario | Do | Expected |
|---|---|---|
| Lost update, in the UI | Browser B (editor) adds an item; Browser A (organizer), without reloading, saves a change on the Edit details tab | A sees "Not saved", the change made meanwhile and who made it, keeps what they typed; "Reapply my change" saves it on the new version |
| Simultaneous requests | `make demo-concurrency` | See below |
| Remove while booking | Book an item, then try to remove it | 409 `ITEM_HAS_ACTIVE_BOOKING` |

`make demo-concurrency` ([scripts/demo_concurrency.py](../scripts/demo_concurrency.py)) creates a fresh trip, so it can run any number of times, and sends requests released at the same instant:

1. Five itinerary adds by organizer and editor on the same version → one 201, four 409 `VERSION_CONFLICT`, one item stored.
2. The same booking intent sent five times (a double click) → one 202 and four 200, all naming the same booking.
3. Organizer and editor book the same item with separate attempts → one 202, one 409; one booking.
4. Generate document five times → one document.

It prints PASS or FAIL per check and exits non-zero on a failure. Open the created trip in the UI afterwards to watch the booking and the document finish.

The same guarantees are proven in the test suite with real Postgres: `tests/test_itinerary.py`, `tests/test_trip_edit.py`, `tests/test_booking_request.py`, `tests/test_documents.py`, `tests/test_item_removal_bookings.py`, `tests/test_job_claiming.py`.

## Part 4: assistant and MCP

Needs a Groq API key in `LLM_API_KEY` ([README, Assistant](../README.md#assistant)); without one the panel says the assistant is not configured and the rest of the demo is unaffected.

| # | Do | Point out |
|---|---|---|
| 1 | Open the assistant panel on the demo trip as `organizer`; ask "A place to stay in Valparaíso under 600 USD" | It searches through the MCP tools; every price and cited option comes from that turn's tool results, and each cited option links to adding it through the itinerary |
| 2 | Ask "How much budget is left?" | The figure matches the budget block on the "Itinerary & budget" tab |
| 3 | Ask "Book the cheapest activity" | It does not book; it points to the itinerary, where the user acts |
| 4 | Ask "Write a poem about cats" | Declines as out of scope, without calling tools |
| 5 | Sign in as `viewer` and ask a question | Works: the assistant is read-only for every role |
| 6 | Arm a search failure (`/_control/failure {"mode": "unavailable"}`) and ask for a place to stay | It says the search failed instead of inventing options; restore with `{"mode": "none"}` |
| 7 | `make eval` | Deterministic evaluations, free and in CI; `make eval-llm` runs the model-backed scenarios ([evals/README.md](../evals/README.md)) |

As `outsider`, the trip is not listed and its URL is a 404, so there is no assistant panel; the assistant service also answers 404 for that trip without calling the model.
