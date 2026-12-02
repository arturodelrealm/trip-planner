---
paths:
  - "src/backend/app/mcp/**"
  - "src/backend/app/assistant/**"
  - "evals/**"
---
# MCP and assistant

Design: [docs/architecture.md §14](../../docs/architecture.md#14-read-only-mcp-layer-and-assistant-us-11-us-12).

## MCP tools

- Read-only. Never expose itinerary edits, booking requests, document generation, or anything that writes
- Import `*.queries` only (enforced by import-linter); reuse the same search service as the UI
- Every tool authenticates the acting user and calls `require_trip_role`; a trip id alone grants nothing
- Results are compact and self-describing for a model: include freshness, estimate vs confirmed, partial/failed state
- Failures return an MCP error with a readable message — never an empty success
- Adding or renaming a tool requires updating the tool-list test and the evaluations

## Assistant

- Discovers and calls tools through an MCP client session to `/mcp` with the caller's token — no direct function calls to services
- System prompt requires grounding in tool results, saying when nothing suitable exists, and reporting tool failures
- Bounded loop: maximum tool calls and total timeout per turn
- Missing `LLM_API_KEY` → "assistant not configured", never a 500
- Log each tool call with arguments, duration, and the turn's `correlation_id`

## Evaluations

- Deterministic evaluations use a scripted fake LLM and run in `make eval` (CI, free)
- Model-backed evaluations run only in `make eval-llm`; document their setup and approximate cost
- The grounding check is deterministic: every price and offer id in an answer must appear in that turn's tool outputs
