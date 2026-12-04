#!/usr/bin/env bash
# Python-side tasks. Runs inside the python-tools container; call it through
# make / ./task.sh / .\tasks.ps1, not directly on the host.
set -euo pipefail

task="${1:-}"
msg="${2:-describe the change}"

BACKEND=src/backend
MOCK=src/provider_mock
ASSISTANT=src/assistant
MOCK_PORT=4010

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
  for p in "$BACKEND" "$MOCK" "$ASSISTANT"; do
    if ready "$p"; then echo "$p"; else skip "$p" >&2; fi
  done
}

# Starts the mock on its test database (created on demand, then reset) in the background
# and sets mock_pid. Argument: supplier timeout in seconds.
start_test_mock() {
  export MOCK_DATABASE_URL="$MOCK_TEST_DATABASE_URL" MOCK_SUPPLIER_TIMEOUT_SECONDS="$1"
  uvp "$MOCK" python -c "import asyncio, os; from provider_mock.db import create_database_if_missing; asyncio.run(create_database_if_missing(os.environ['MOCK_DATABASE_URL']))"
  # Started from the environment synced above rather than through `uv run`, so mock_pid is
  # uvicorn itself and stop_test_mock really stops it.
  "/venvs/$(basename "$MOCK")/bin/uvicorn" provider_mock.main:app --port "$MOCK_PORT" --app-dir "$MOCK" --no-access-log &
  mock_pid=$!
  for _ in $(seq 1 30); do
    python -c "import urllib.request; urllib.request.urlopen('http://localhost:$MOCK_PORT/healthz')" 2>/dev/null && break
    sleep 1
  done
  python -c "import urllib.request; urllib.request.urlopen(urllib.request.Request('http://localhost:$MOCK_PORT/_control/reset', method='POST'))"
}

# Stops the test mock and waits until its port is free, so the next task can start its own.
stop_test_mock() {
  kill "${mock_pid:-}" 2>/dev/null || true
  wait "${mock_pid:-}" 2>/dev/null || true
  for _ in $(seq 1 20); do
    python -c "import urllib.request; urllib.request.urlopen('http://localhost:$MOCK_PORT/healthz')" 2>/dev/null || return 0
    sleep 0.5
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
      if ready "$ASSISTANT"; then uvp "$ASSISTANT" ruff format evals; uvp "$ASSISTANT" ruff check --fix evals; fi
      ;;
    format-check)
      for p in $(python_projects); do uvp "$p" ruff format --check "$p"; done
      if ready "$ASSISTANT"; then uvp "$ASSISTANT" ruff format --check evals; fi
      ;;
    lint)
      for p in $(python_projects); do uvp "$p" ruff check "$p"; done
      if ready "$ASSISTANT"; then uvp "$ASSISTANT" ruff check evals; fi
      ;;
    typecheck)
      for p in $(python_projects); do (cd "$p" && UV_PROJECT_ENVIRONMENT="/venvs/$(basename "$p")" uv run mypy); done
      ;;
    lint-imports)
      if ready "$BACKEND"; then (cd "$BACKEND" && UV_PROJECT_ENVIRONMENT=/venvs/backend uv run lint-imports); else skip "$BACKEND"; fi
      ;;
    test)
      if ! ready "$BACKEND"; then skip "$BACKEND"; return 0; fi
      # Provider tests talk to a real mock over HTTP: a dedicated instance on its test
      # database, so /_control changes never reach the mock of the running stack. Its
      # supplier timeout (1 s) is longer than the short read timeout of the timeout tests.
      if ready "$MOCK"; then
        start_test_mock 1
        trap 'stop_test_mock; trap - RETURN' RETURN
        export PROVIDER_TEST_BASE_URL="http://localhost:$MOCK_PORT"
      fi
      # PYTEST_ARGS is split into words on purpose; paths are relative to src/backend.
      # shellcheck disable=SC2086
      (cd "$BACKEND" && UV_PROJECT_ENVIRONMENT=/venvs/backend uv run pytest ${PYTEST_ARGS:-})
      # The assistant service needs no database or mock: its tests fake the MCP server and model.
      if [[ -z "${PYTEST_ARGS:-}" ]] && ready "$ASSISTANT"; then
        (cd "$ASSISTANT" && UV_PROJECT_ENVIRONMENT=/venvs/assistant uv run pytest)
      fi
      ;;
    test-mock)
      if ready "$MOCK"; then uvp "$MOCK" pytest "$MOCK"; else skip "$MOCK"; fi
      ;;
    contract-test)
      if ! ready "$MOCK"; then skip "$MOCK"; return 0; fi
      start_test_mock 0
      # The trap removes itself so it does not fire again when later tasks return.
      trap 'stop_test_mock; trap - RETURN' RETURN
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
      # Evaluations exercise the assistant, so they run in its environment.
      if ready "$ASSISTANT" && [[ -d evals/deterministic ]]; then uvp "$ASSISTANT" pytest evals/deterministic; else echo "No deterministic evaluations yet; skipping."; fi
      ;;
    eval-llm)
      if [[ -z "${LLM_API_KEY:-}" ]]; then
        echo "LLM_API_KEY is not set. Model-backed evaluations need a key and cost money; see README." >&2
        exit 1
      fi
      if ready "$ASSISTANT" && [[ -d evals/llm ]]; then uvp "$ASSISTANT" pytest evals/llm; else echo "No model-backed evaluations yet; skipping."; fi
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
