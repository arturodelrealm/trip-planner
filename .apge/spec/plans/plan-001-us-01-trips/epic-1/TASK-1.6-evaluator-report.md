## TASK-1.6 — Trips UI: list, create form with field errors, detail

Evaluated 2026-12-02 on `feat/us-01-trips` (uncommitted working tree). I ran `./task.sh check`, ran 21 mutations on a scratch copy of `src/frontend` (the working tree was not touched), and called the real API through the Vite proxy at `http://localhost:5183/api`.

### Artifacts
- [PASS] `src/frontend/src/lib/money.ts` + `money.test.ts`: `formatMoney(amount, currency)` works on the string only, with no `Number`/`parseFloat`.
- [PASS] `src/frontend/src/services/trips.ts`: `listTrips`, `getTrip` (id passed through `encodeURIComponent`), `createTrip`. `Trip` and `TripCreate` match `TripOut`/`TripCreate`.
- [PASS] `src/frontend/src/hooks/useTrips.ts`: `useTrips`, `useTrip`, `useCreateTrip`. On success the hook seeds the detail cache from the 201 body and invalidates the list.
- [PASS] `src/frontend/src/pages/{TripsPage,NewTripPage,TripPage}.tsx` and their tests.
- [PASS] `src/frontend/src/routes.ts`: adds `Paths.newTrip` and `Paths.trip(id)`. `App.tsx` wires `/trips`, `/trips/new`, `/trips/:tripId`, and a catch-all that redirects to `/trips`.
- [PASS] Shared test helpers: `src/test/fixtures.ts` (`tripFixture`) and `src/test/render.tsx` (`requestTo`).
- [PASS] `TASK-1.6-notes.md` records the deviation from "verbatim" to `formatMoney`.

### Acceptance criteria
1. [PASS] `NewTripPage.test.tsx`: a 422 with `body.ends_on` and `body.destinations.1` errors shows both messages. Each is linked to its field or fieldset through `aria-describedby` (the test asserts `toHaveAccessibleDescription` and `aria-invalid`). No form-level alert appears and the location stays `/trips/new`. A 201 navigates to `/trips/{id}` and shows the server's `3,000.00 USD` for a typed `3000`. The test uses index `.1` where the backlog said `.0`. That is equivalent, and it matches what the real API returns for a blank second destination (checked with curl).
2. [PASS] `TripsPage.test.tsx`: renders name, destinations, link to the detail page, and both roles. Shows the empty state for `[]`.
3. [PASS] `TripPage.test.tsx`: renders every saved field and the budget as `1,234,567,890.12 USD`. A 404 shows "Trip not found." The task asked for the budget "verbatim". The page uses the shared `formatMoney` instead, which only adds grouping separators and the currency and never changes a digit. This follows the operator's shared-money requirement and is recorded in the notes. Accepted. (See MED-1 on the strength of the 404 test.)
3a. [PASS] `TripsPage.test.tsx` "returns to sign-in and forgets the session when the session has expired": starts signed in, `GET /trips` returns 401, and the test asserts the Sign in heading, location `/login`, and an empty `sessionStorage`. Making the unauthorized handler stop calling `clear()` fails 3 tests. TASK-1.5 MED-2 is closed. TASK-1.5 MED-1 is also closed: removing `setAuthToken` in `signIn` fails 1 test, and removing it from session restore fails 3.
4. [PASS] `./task.sh check` exits 0. Backend: ruff, mypy, import-linter (3 contracts kept), and 74 pytest tests pass. Frontend: lint, format check, build, and 26 Vitest tests in 6 files ran. The provider mock and evals are skipped because they are not bootstrapped yet.

### Specifications
- [PASS] 422 handling: `fields` comes from `ApiError` (built in `services/api.ts`). Known fields render beside their inputs. Unknown fields, or errors without field details, render a form-level alert that starts with "The trip was not saved." The page does not navigate because navigation sits only in the mutation's `onSuccess`. A mutation that navigates on any outcome fails 2 tests.
- [PASS] Nothing claims a save before the 201: no optimistic update, and the detail cache is seeded only from the 201 body.
- [PASS] The budget is sent as the typed string (test asserts `"3000"`). Sending it as `Number(budget)` fails the test. The UI never computes money.
- [PASS] Double-submit: the submit button is `disabled={createTrip.isPending}` and the label changes to "Saving…". Removing `disabled` fails the test.
- [PASS] A nonparticipant gets 404 `{"code":"NOT_FOUND","message":"Trip not found."}` from the real API (outsider token on the demo trip through the proxy). The UI maps `status === 404` to "Trip not found."
- [PASS] Real API, checked with curl through the proxy: a 422 for a blank destination, `travelers: null`, and a 3-decimal budget returns `body.destinations.1`, `body.travelers`, and `body.budget_amount`. All three map to fields the form knows.
- [WARN] Production `QueryClient` (`src/main.tsx`) keeps TanStack's default `retry: 3` with exponential backoff. A 404 detail (the nonparticipant case) shows "Loading trip…" for about 7 s and sends 4 requests before "Trip not found." appears. Tests use `retry: false`, so they hide this. See MED-2.

### Invariants
- [PASS] Invariant 2: no save is reported before the backend's 201.
- [PASS] Invariant 4: no float arithmetic on money in the UI. `formatMoney` is string-only. Grep for `Number(`/`parseFloat` under `src` finds only `travelers` in `NewTripPage.tsx`.
- [PASS] Invariant 5: no new server entry point. The UI relies on the backend's 404 and does not branch on role for security.
- [PASS] Invariant 1: `openAPI.json` untouched, no provider access.
- N/A: bookings, jobs, versions (no trip writes besides create), documents.

### Test quality
- [PASS] `fetch` is stubbed at the network boundary. Router, providers, services, hooks, and pages run for real.
- [PASS] Mutations caught (14): submit not disabled; navigation on any outcome; `ends_on` error bound to the wrong field; form alert shown for mapped field errors; budget sent as a number; 401 handler not clearing; signIn/restore token not set; role hidden in list; `destinations` missing from known fields; raw budget instead of `formatMoney`; no empty state; version hardcoded; travelers ignored on submit.
- [WARN] Mutation `notFound = false` in `TripPage.tsx` (so every error renders `Could not load the trip: ${message}`) **survives**. The backend message is also "Trip not found.", and `toHaveTextContent` matches substrings, so the test proves only that the server's message is echoed, not the UI's 404 mapping. The visible outcome is still correct today, which is why this is MED and not HIGH. See MED-1.
- [WARN] Mutation `formatMoney` → `Number(amount).toLocaleString(...)` **survives**. The test named "keeps amounts a float could not represent exactly" uses `9999999999.99`, which a double formats exactly. No in-range `NUMERIC(12,2)` value can expose a float here, so the test name overclaims. See LOW-1.
- [WARN] Mutation "travelers hardcoded to 3 on the detail page" survives because the fixture uses 3. See LOW-2.
- [WARN] Removing `invalidateQueries` and removing `setQueryData` both survive. The impact is small: the list refetches on mount anyway (`staleTime` 0), and the detail page refetches. Removing the `/` → `/trips` redirect also survives (no test). See LOW-3.

### Conventions and quality
- [PASS] HTTP only in `services/` (`apiFetch` is the only `fetch` caller). Server state goes through TanStack Query. TypeScript is strict with no `any`.
- [PASS] Money formatting lives in the shared `src/lib/money.ts`, as the operator required. `TripRole`/`ErrorCode` come from `src/constants.ts`, and paths from `Paths`.
- [WARN] `NewTripPage.tsx` (170 lines) holds a generic `Field` component, the `FORM_FIELDS` partition logic (field errors vs unmatched errors vs form-level alert), and the form state. The partition and the labelled field with a linked error are what every later form (itinerary, members, edits) needs. Under the operator's "reusable code in shared places" rule and "pages thin; flows in hooks", they belong in `components/` and a hook or `lib/`. See MED-3.
- [WARN] Literals: `currency` is typed `string` and the fixture uses `'USD'` with no frontend `Currency` constant; the test uses `'INTERNAL_ERROR'`, which is not in `ErrorCode`. See LOW-4.
- [PASS] English throughout; comments explain reasons; no secrets; no backend change.

### Verdict: PASS

No HIGH findings. Every acceptance criterion holds, including 3a carried over from TASK-1.5, and both TASK-1.5 MED findings are closed. Three MED findings should be addressed: a 404 test that does not pin the UI's mapping, production retry delaying "Trip not found", and form plumbing that is reusable but lives in the page.

### Recommendations
1. **Pin the 404 mapping in `TripPage.test.tsx`.** The 404 stub returns the same text the UI maps to, so a page that just echoes `error.message` passes. Stub the 404 with a different message (for example `"No such resource."`) and assert the alert text is exactly `Trip not found.`. Optionally add a 500 case that asserts the generic "Could not load the trip" text. Severity: MED.
2. **Do not retry 4xx queries in production.** `src/main.tsx` uses `new QueryClient()` with the default `retry: 3`. A nonparticipant waits about 7 s ("Loading trip…") and 4 requests go out before "Trip not found." appears. Configure `retry` to skip `ApiError` with `status < 500` (for example `retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 3`) in the one place the client is created. Severity: MED.
3. **Move reusable form plumbing out of the page.** Move `Field` (label, input, linked error, `aria-invalid`) to `src/components/Field.tsx`. Move the split of `ApiError.fields` into known fields and unmatched errors (plus the "show form-level error" rule) into a small shared function in `src/lib/` or into the hook, so later forms reuse it instead of copying it. The page should keep only layout and local input state. Severity: MED.
4. **Misleading money test name.** `money.test.ts` "keeps amounts a float could not represent exactly" passes with a float-based formatter. Either use a value beyond double precision (for example `'12345678901234567.89'`) to actually pin string-only handling, or rename the test to state what it checks. Severity: LOW.
5. **Use distinct fixture values in the detail test.** `travelers: 3` and the `getByText('3')`/`getByText('4')` checks would also match hardcoded values or other text. Use distinctive values (for example `travelers: 7`) or scope assertions to the matching `<dd>`. Severity: LOW.
6. **Untested wiring.** Nothing tests the `/` → `/trips` redirect, the list invalidation after create, or the detail cache seeding. Add one test for the root redirect. The other two are optional given refetch-on-mount. Severity: LOW.
7. **Constants.** Add a frontend `Currency` constant (`USD`) and type `Trip.currency` with it (the fixture then uses `Currency.USD`). Avoid the `'INTERNAL_ERROR'` literal in the test, or add it to `ErrorCode` if the backend defines it. Severity: LOW.
