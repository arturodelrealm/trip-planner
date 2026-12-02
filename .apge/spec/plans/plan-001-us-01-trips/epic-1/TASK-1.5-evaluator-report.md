## TASK-1.5 — Frontend bootstrap, compose wiring, and login

Evaluated 2026-12-02 on `feat/us-01-trips` (uncommitted working tree).

### Artifacts
- [PASS] `src/frontend/` — Vite react-ts project; `package.json` has `dev`, `build` (`tsc -b && vite build`), `lint`, `format`, `format:check`, `test` (`vitest run`); all required deps present; TypeScript pinned `~6.0` with `typescript-eslint` flat config (operator decision).
- [PASS] `src/frontend/vite.config.ts` — `/api` proxy to `process.env.API_PROXY_TARGET ?? 'http://localhost:8020'`, prefix stripped; Vitest `jsdom` + setup file.
- [PASS] `src/frontend/src/services/api.ts` — single `fetch` wrapper, bearer header, `ApiError { status, code, message, fields }`, `onUnauthorized` on 401.
- [PASS with deviation] `src/frontend/src/services/auth.ts` — `login`, `logout`; **`me` is missing** (spec lists `login`, `logout`, `me`); not recorded in the generator notes. See LOW-1.
- [PASS] `src/frontend/src/constants.ts` — `ErrorCode`, `TripRole` as `as const` objects with derived types.
- [PASS] `src/frontend/src/hooks/useAuth.ts` + `src/frontend/src/components/AuthProvider.tsx` — token in memory (`api.ts`) and `sessionStorage`; 401 clears and routes to `/login`.
- [PASS] `src/frontend/src/pages/LoginPage.tsx`, `src/frontend/src/App.tsx`, `src/frontend/src/components/ProtectedLayout.tsx`, `src/frontend/src/index.css` — `/login`, protected layout with display name and "Sign out", plain CSS.
- [PASS] `docker-compose.yml` — `frontend` service (`node:22-alpine`, bind mount + `frontend_node_modules` volume, `npm install && npm run dev -- --host 0.0.0.0`), `${FRONTEND_PORT:-5183}:5173`, `API_PROXY_TARGET=http://api:8000`, wget healthcheck with 120s start period, `depends_on: api (service_healthy)`; header comment updated.
- [PASS] `.env.example` — `FRONTEND_PORT=5183`.

### Acceptance criteria
1. [PASS] `api.test.ts` — error body → `ApiError` with field map (`body.ends_on` → `ends_on`, `body.destinations.1`/`.2` → `destinations`, first message wins); 401 with a session calls the handler; failed sign-in 401 does not; bearer header sent with a token and omitted without. 5 tests pass. Mutations "no `body.` strip" and "drop the `authToken` guard on 401" are both caught (verified on a scratch copy).
2. [PASS] `LoginPage.test.tsx` — successful login stores the token in `sessionStorage`, shows the user, location `/trips`, request body checked; 401 shows "Invalid username or password." in `role="alert"`, stays on `/login`, nothing stored. Also: unauthenticated `/trips` redirects to `/login`; sign-out calls `/api/auth/logout` and clears storage. 4 tests pass.
3. [PASS] `./task.sh check` exit 0. Output shows `eslint .`, `prettier --check .` ("All matched files use Prettier code style!"), `tsc -b && vite build` (144 modules), and `vitest run` (2 files, 9 tests passed) running, not skipped. Backend: ruff, mypy (44 files), import-linter, 74 pytest passed. Only provider-mock and evals skip (not bootstrapped).
4. [PASS] `docker compose ps`: `assignment-frontend-1` Up (healthy), `0.0.0.0:5183->5173`. `curl http://localhost:5183/` → 200 `text/html`, `<title>Travel planner</title>`, `#root`; deep link `/trips` → 200. `curl http://localhost:5183/api/healthz` → 200 `{"status":"ok"}`. `POST /api/auth/login` with a wrong password through the proxy → 401 `{"code":"INVALID_CREDENTIALS","message":"Invalid username or password.",...}`.

### Specifications
- [PASS] HTTP only in `services/` — the only `fetch(` call outside tests is `src/services/api.ts:56`; pages and the provider use `services/auth.ts`.
- [PASS] Login errors show the backend message — `LoginPage.tsx` renders `ApiError.message`; verified in test and against the live API message.
- [PASS] `./task.sh check` runs the four frontend steps (see AC3).
- [PASS] 401 handling — `api.ts` calls `onUnauthorized` only when a token was sent (a failed sign-in is also 401); `AuthProvider` clears storage, the in-memory token, and the query cache, then navigates to `/login`. Logic correct by reading; see MED-2 for test coverage.
- [PASS] No tokens in URLs — grep for `token=`/`?token` finds nothing; token travels only in the `Authorization` header.
- [PASS] TypeScript strict and no `any` — `"strict": true` in both tsconfigs; `tseslint.configs.strict` (includes `no-explicit-any`); grep finds no `any`, `@ts-ignore`, `as unknown as`, or `eslint-disable`. The only rule override (`react-refresh/only-export-components` for tests/helpers) is scoped and justified.

### Invariants
- [PASS] Invariant 5 (authorization) — no new server entry point; the SPA relies on the backend for auth, and the dev proxy does not bypass it.
- [PASS] Invariant 1 — `openAPI.json` untouched; frontend does not touch the provider or `/_control/*`.
- [PASS] Invariant 2 — nothing claims success before the server responds; sign-in stores the session only after a 200.
- N/A — money, bookings, jobs, versions, documents are not touched by this task.

### Test quality
- [PASS] `fetch` is stubbed at the network boundary; services, provider, routing, and pages run for real (`src/test/render.tsx`).
- [WARN] Mutation "`signIn` does not call `setAuthToken(next.token)`" **survives** (9/9 pass). After a real sign-in, every later request would go out without a bearer header until a page reload, and the 401s would not even trigger the sign-out (no token was sent). The login test asserts only `sessionStorage`. See MED-1.
- [WARN] Mutation "unauthorized handler is a no-op" (`setUnauthorizedHandler(() => {})` in `AuthProvider`) **survives**. The spec item "401 clears it and routes to `/login`" is tested only at the `api.ts` callback level; no test drives a signed-in app to a 401 and asserts the redirect and cleared storage. See MED-2.
- [WARN] Mutation "stored session is not loaded into the in-memory token on start" (remove `setAuthToken(stored?.token ?? null)`) **survives**: reload-persistence of the session is not pinned. See MED-1.
- [PASS] Mutations caught: no `body.` prefix strip; 401 handler fires without a session.

### Conventions and quality
- [PASS] `./task.sh check` green; Prettier, ESLint, build clean.
- [PASS] Simplicity — one fetch wrapper, a context + hook, no global store, no component library; test helpers in a shared `src/test/render.tsx` for reuse by later pages (matches the operator's "shared, reusable places" requirement).
- [PASS] Operator decisions respected — ESLint with TS `~6.0`, host port 5183; both recorded in `plan.md` changelog and backlog.
- [WARN] Magic strings — fallback code `'HTTP_ERROR'` (`api.ts`) is not in `ErrorCode`; the storage key `'travel.session'` is a private constant in `AuthProvider.tsx` but retyped in `src/test/render.tsx` and `LoginPage.test.tsx`; route paths `'/login'`/`'/trips'` repeated across four files. See LOW-2.
- [WARN] `README.md:5` still says the frontend is not built and does not mention `http://localhost:5183`. See LOW-3.
- [PASS] English throughout; no secrets; no backend schema change.

### Verdict: PASS

No HIGH findings. All four acceptance criteria verified by running them. Two MED test-coverage gaps on the session wiring should be closed, at the latest together with TASK-1.6, since every later page depends on it.

### Recommendations
1. **Pin the in-memory token wiring with a test** — `src/frontend/src/components/AuthProvider.tsx` (`signIn` → `setAuthToken`, and the `useState` initializer that loads the stored token). Add a test that signs in through the form, then triggers an authenticated request (or, for the reload case, starts with `signedIn()`), and asserts the request carries `Authorization: Bearer <token>`. Today, removing either `setAuthToken` call passes all tests. Severity: MED.
2. **Test the app-level 401 flow** — add a test that starts with `signedIn()`, makes a request that gets a 401 `NOT_AUTHENTICATED`, and asserts the app lands on `/login`, `sessionStorage` is empty, and the user name is gone. Today a no-op unauthorized handler passes all tests. (In TASK-1.6 a `TripsPage` 401 case would cover this naturally.) Severity: MED.
3. **`me` missing from `services/auth.ts`** — the backlog lists `login`, `logout`, `me`; only two exist and the deviation is not in the notes. Either add `me` when a caller needs it (e.g. to validate a restored session) or record the omission in the generator notes; do not add it unused. Severity: LOW.
4. **Shared constants** — add the fallback error code to `ErrorCode` (or type `ApiError.code` as `ErrorCode | string` and export the fallback); export the session storage key from one module and import it in `src/test/render.tsx` and `LoginPage.test.tsx`; consider a small `routes` constant before TASK-1.6 adds more paths. Severity: LOW.
5. **README status** — update `README.md:5` and add the frontend URL (`http://localhost:5183`, `FRONTEND_PORT`). Severity: LOW.
6. **Concurrent `npm install` on the shared `frontend_node_modules` volume** — the `frontend` service and `node-tools` both run `npm install` into the same volume; a `check` started while the dev server boots could race. Acceptable for local dev; note it or install only in one place. Severity: LOW.
