## TASK-1.5 — Generator notes

### Deviations from spec
- The current Vite template (`create-vite@latest --template react-ts`) generates TypeScript 7 and oxlint, and `typescript-eslint` supports only TypeScript < 6.1. The operator chose to keep ESLint: TypeScript is pinned to `~6.0`, oxlint and `.oxlintrc.json` were removed, and `eslint.config.js` is a standard `typescript-eslint` flat config (strict) with `react-hooks`, `react-refresh`, and `eslint-config-prettier`. It is the only hand-written config; Vite and tsconfig scaffolding are as generated, plus an explicit `"strict": true`.
- Frontend host port defaults to 5183 (`FRONTEND_PORT`): 5173 was already taken by an unrelated app on this machine, and the project already offsets its ports (API 8020, Postgres 5442). The container still listens on 5173.
- `/trips` renders a placeholder heading until TASK-1.6 replaces it.

### Non-obvious choices
- The session token lives in `services/api.ts` (memory) for requests, and `AuthProvider` persists `{token, user}` in `sessionStorage` so a page reload keeps the session within the tab.
- A 401 only ends the session when a token was sent; a failed sign-in is also a 401 but has no session to end.
- `src/test/render.tsx` holds reusable test helpers (`renderApp`, `signedIn`, `mockFetch`) for TASK-1.6 and later pages. `fetch` is stubbed at the network boundary; services, hooks, and routing run for real.
- `react-refresh/only-export-components` is disabled only for test files and helpers.

### Verification
- `./task.sh check` exit 0; frontend lint, format check, build, and 9 Vitest tests ran (not skipped).
- `docker compose up -d --build --wait`: `frontend` healthy; `http://localhost:5183/` → 200; `/api/healthz` → `{"status":"ok"}` through the proxy; `/api/auth/login` with a wrong password → 401 `INVALID_CREDENTIALS`.

### Fixes after the PASS evaluation
- MED-1: login tests assert that the request after sign-in carries `Bearer <new token>` and that a session restored from `sessionStorage` authenticates requests. Removing `setAuthToken(next.token)` now fails a test (checked).
- MED-2: the app-level 401 flow (signed in → 401 → back to `/login`, storage cleared) is tested in TASK-1.6 on the trips page, the first page that loads data; added to its acceptance criteria.
- LOW-1: `me()` is not added: nothing calls it yet (the user comes from the login response). Recorded here instead.
- LOW-2: `ErrorCode.HttpError`, `SESSION_STORAGE_KEY` (in `constants.ts`), and `Paths` (in `routes.ts`) replace repeated literals.
- LOW-3: README is updated in the finish step. LOW-4 (shared `node_modules` volume between the dev server and `node-tools`): accepted for local development; noted as a limitation.
