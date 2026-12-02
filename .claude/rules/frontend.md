---
paths:
  - "src/frontend/**/*.{ts,tsx}"
---
# Frontend conventions

Visual polish is not evaluated; clear outcomes are.

- React + TypeScript strict + Vite; avoid `any`
- Pages thin; logic in hooks; HTTP only in `services/`
- Server state through TanStack Query; no hand-rolled caches or global stores for API data
- SSE through `@microsoft/fetch-event-source` (sends the `Authorization` header); never put tokens in URLs
- Display what the backend computes (totals, statuses, permissions); do not reimplement it
- Always show freshness and the difference between estimate, expired, pending, unknown, confirmed, failed, and rejected
- Show whether an edit was saved; on 409 show what changed and let the user reload and reapply
- SSE events are hints: on reconnect, refetch the snapshot
- Hide controls the role cannot use, but never rely on that for security
- Do not hand-write Vite or tsconfig scaffolding; generate it with the CLI
