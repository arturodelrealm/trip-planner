## TASK-1.6 — Generator notes

### Deviations from spec
- Criterion 3 says the detail page renders `budget_amount` "verbatim". It is displayed through the shared `lib/money.ts` `formatMoney`, which adds thousands separators and the currency but never changes a digit (`"1234567890.12"` → `1,234,567,890.12 USD`). The test asserts that exact output.

### Non-obvious choices
- The form uses `noValidate` and sends values as entered (`travelers` as a number or `null`, budget as the typed string). The backend is the single source of validation, so its `details.fields` messages appear next to each field rather than in competing browser messages.
- Field errors are linked through `aria-describedby` and `aria-invalid`, not placed inside the `<label>`, so the input's accessible name stays the field label. Tests assert `toHaveAccessibleDescription`.
- Errors for fields the form does not know, or errors without field details (for example a 500), show a form-level alert that starts with "The trip was not saved."
- On 201 the response (the stored trip) seeds the detail query cache and the list is invalidated; the detail page then shows server data.
- Reusable pieces: `formatMoney` in `src/lib/money.ts` (string-only, no float), `tripFixture` in `src/test/fixtures.ts`, `requestTo` in `src/test/render.tsx`, and `Paths.newTrip` / `Paths.trip(id)` in `src/routes.ts`.
- The app-level 401 flow carried over from the TASK-1.5 evaluation is covered by `TripsPage.test.tsx` ("returns to sign-in and forgets the session when the session has expired").
- Login tests now find requests by URL (`requestTo`), because `/trips` loads data after sign-in.

### Fixes after the PASS evaluation
- MED-1: the 404 test stubs a different backend message and asserts the alert reads exactly "Trip not found.".
- MED-2: `src/lib/queryClient.ts` (`createQueryClient`, `shouldRetry`) never retries a 4xx and retries 5xx/network failures at most three times. Production and tests use the same factory; the 404 test asserts a single request.
- MED-3: `Field` moved to `src/components/Field.tsx` and the field/form error split to `src/lib/formErrors.ts`, both unit-tested and reusable by later forms.
- LOW-1: the float test uses `12345678901234567.89`, which a float would change. LOW-2: the detail test uses 7 travelers, distinct from the fixture default. LOW-4: `Currency` and `ErrorCode.InternalError` constants.
- Not changed: LOW-3 (`/` redirect, list refresh after create, detail cache seeding are not separately tested).
