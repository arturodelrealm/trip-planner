---
paths:
  - "src/frontend/**/*.{ts,tsx}"
---
# Frontend conventions

Visual polish is not evaluated; clear outcomes are.

- TypeScript strict; avoid `any`
- Pages thin; logic in hooks; HTTP only in `services/`
- Display what the backend computes (totals, statuses, permissions); do not reimplement it
- Always show freshness and the difference between estimate, expired, pending, unknown, confirmed, failed, and rejected
- Show whether an edit was saved; on 409 show what changed and let the user reload and reapply
- SSE events are hints: on reconnect, refetch the snapshot
- Hide controls the role cannot use, but never rely on that for security
- Do not hand-write Vite or tsconfig scaffolding; generate it with the CLI
