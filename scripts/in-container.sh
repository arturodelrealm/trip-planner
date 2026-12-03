#!/usr/bin/env bash
# Python-side tasks. Runs inside the python-tools container; call it through
# make / ./task.sh / .\tasks.ps1, not directly on the host.
set -euo pipefail

task="${1:-}"
msg="${2:-describe the change}"

BACKEND=src/backend
MOCK=src/provider_mock
MOCK_PORT=4010

command -v uv >/dev/null || pip install -q uv==0.12.7

ready() { [[ -f "$1/pyproject.toml" ]]; }
skip() { echo "$1 is not bootstrapped yet (no pyproject.toml); skipping $task."; }

# Run a command inside a project's environment. Environments live in a Docker
# volume so they never clash with a host virtualenv.
uvp() {
  local project="$1"
  shift
  UV_PROJECT_ENVIRONMENT="/venvs/$(basename "$project")" uv run --project "$project" "$@"
}

python_projects() {
  for p in "$BACKEND" "$MOCK"; do
    if ready "$p"; then echo "$p"; else skip "$p" >&2; fi
  done
}

slug() { echo "$1" | tr '[:upper:]' '[:lower:]' | tr ' ' '_' | tr -cd 'a-z0-9_'; }

run_task() {
  local task="$1"
  case "$1" in
    contract-unchanged)
      sha256sum -c scripts/openapi.sha256
      ;;
    format)
      for p in $(python_projects); do uvp "$p" ruff format "$p"; uvp "$p" ruff check --fix "$p"; done
      ;;
    format-check)
      for p in $(python_projects); do uvp "$p" ruff format --check "$p"; done
      ;;
    lint)
      for p in $(python_projects); do uvp "$p" ruff check "$p"; done
      ;;
    typecheck)
      for p in $(python_projects); do (cd "$p" && UV_PROJECT_ENVIRONMENT="/venvs/$(basename "$p")" uv run mypy); done
      ;;
    lint-imports)
      if ready "$BACKEND"; then (cd "$BACKEND" && UV_PROJECT_ENVIRONMENT=/venvs/backend uv run lint-imports); else skip "$BACKEND"; fi
      ;;
    test)
      if ready "$BACKEND"; then uvp "$BACKEND" pytest "$BACKEND"; else skip "$BACKEND"; fi
      ;;
    test-mock)
      if ready "$MOCK"; then uvp "$MOCK" pytest "$MOCK"; else skip "$MOCK"; fi
      ;;
    contract-test)
      if ! ready "$MOCK"; then skip "$MOCK"; return 0; fi
      # Runs against the mock's test database, created on demand and reset first.
      export MOCK_DATABASE_URL="$MOCK_TEST_DATABASE_URL" MOCK_SUPPLIER_TIMEOUT_SECONDS=0
      uvp "$MOCK" python -c "import asyncio, os; from provider_mock.db import create_database_if_missing; asyncio.run(create_database_if_missing(os.environ['MOCK_DATABASE_URL']))"
      uvp "$MOCK" uvicorn provider_mock.main:app --port "$MOCK_PORT" --app-dir "$MOCK" &
      local pid=$!
      # The trap removes itself so it does not fire again when later tasks return.
      trap 'kill "${pid:-}" 2>/dev/null || true; trap - RETURN' RETURN
      for _ in $(seq 1 30); do
        python -c "import urllib.request; urllib.request.urlopen('http://localhost:$MOCK_PORT/healthz')" 2>/dev/null && break
        sleep 1
      done
      python -c "import urllib.request; urllib.request.urlopen(urllib.request.Request('http://localhost:$MOCK_PORT/_control/reset', method='POST'))"
      uvp "$MOCK" schemathesis --config-file "$MOCK/schemathesis.toml" run openAPI.json --url "http://localhost:$MOCK_PORT/v1" \
        --header "Authorization: Bearer ${PROVIDER_TOKEN}"
      ;;
    migrate)
      if ready "$BACKEND"; then (cd "$BACKEND" && UV_PROJECT_ENVIRONMENT=/venvs/backend uv run alembic upgrade head); else skip "$BACKEND"; fi
      ;;
    makemigration)
      if ready "$BACKEND"; then (cd "$BACKEND" && UV_PROJECT_ENVIRONMENT=/venvs/backend uv run alembic revision --autogenerate -m "$(slug "$msg")"); else skip "$BACKEND"; fi
      ;;
    check-migrations)
      if ready "$BACKEND"; then (cd "$BACKEND" && UV_PROJECT_ENVIRONMENT=/venvs/backend uv run alembic upgrade head && UV_PROJECT_ENVIRONMENT=/venvs/backend uv run alembic check); else skip "$BACKEND"; fi
      ;;
    eval)
      if ready "$BACKEND" && [[ -d evals/deterministic ]]; then uvp "$BACKEND" pytest evals/deterministic; else echo "No deterministic evaluations yet; skipping."; fi
      ;;
    eval-llm)
      if [[ -z "${LLM_API_KEY:-}" ]]; then
        echo "LLM_API_KEY is not set. Model-backed evaluations need a key and cost money; see README." >&2
        exit 1
      fi
      if ready "$BACKEND" && [[ -d evals/llm ]]; then uvp "$BACKEND" pytest evals/llm; else echo "No model-backed evaluations yet; skipping."; fi
      ;;
    check-python)
      for t in contract-unchanged format-check lint typecheck lint-imports check-migrations test test-mock contract-test eval; do
        echo "==> $t"
        run_task "$t"
      done
      ;;
    *)
      echo "Unknown task: $1. Run ./task.sh help" >&2
      exit 1
      ;;
  esac
}

run_task "$task"
