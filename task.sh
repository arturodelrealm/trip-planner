#!/usr/bin/env bash
# Task runner for Git Bash / Linux / macOS. Only Docker is required on the host.
# Usage: ./task.sh <task> [message]
set -euo pipefail
cd "$(dirname "$0")"

task="${1:-help}"
msg="${2:-describe the change}"

compose() { docker compose "$@"; }

py() { compose --profile tools run --rm -T python-tools bash scripts/in-container.sh "$@"; }

node() {
  if [[ ! -f src/frontend/package.json ]]; then
    echo "src/frontend is not bootstrapped yet (no package.json); skipping."
    return 0
  fi
  compose --profile tools run --rm -T node-tools sh -c "npm install --no-audit --no-fund && $1"
}

# Control calls run inside the provider-mock container, so they need no host tools.
mock_control() {
  compose exec -T provider-mock python -c "import json,sys,urllib.request as u; m,p,x=(sys.argv[1:]+[''])[:3]; b=json.dumps({'advanceMinutes': float(x)}).encode() if x else None; r=u.Request('http://localhost:4010/_control/'+p, data=b, method=m, headers={'Content-Type': 'application/json'}); print(json.dumps(json.load(u.urlopen(r)), indent=2))" "$@"
}

minutes() { [[ "$1" =~ ^[0-9]+([.][0-9]+)?$ ]] && echo "$1" || echo 15; }

print_help() {
  cat <<'EOF'
Usage: make <task>  |  ./task.sh <task>  |  .\tasks.ps1 <task>

Run:        up, down, reset (drops volumes), logs, shell
Database:   migrate, makemigration MSG='…', check-migrations
Checks:     check (everything), contract-unchanged, format, format-check, lint,
            typecheck, lint-imports
Tests:      test, test-mock, contract-test
Mock:       mock-state, mock-clock MSG=<minutes>, mock-clock-reset, mock-reset
Frontend:   lint-frontend, format-frontend, format-check-frontend,
            build-frontend, test-frontend
Demo:       demo-concurrency (simultaneous requests against the running stack)
Evals:      eval (deterministic, free), eval-llm (needs LLM_API_KEY, costs money)
Git hooks:  pre-commit-install, pre-commit-run
EOF
}

case "$task" in
  help) print_help ;;
  up) compose up --build ;;
  down) compose down ;;
  reset) compose down -v ;;
  logs) compose logs -f ;;
  shell) compose --profile tools run --rm python-tools bash ;;
  lint-frontend) node "npm run lint" ;;
  format-frontend) node "npm run format" ;;
  format-check-frontend) node "npm run format:check" ;;
  build-frontend) node "npm run build" ;;
  test-frontend) node "npm test" ;;
  check)
    py check-python
    for t in "npm run lint" "npm run format:check" "npm run build" "npm test"; do node "$t"; done
    ;;
  mock-state) mock_control GET state ;;
  mock-clock) mock_control POST clock "$(minutes "$msg")" ;;
  mock-clock-reset) mock_control DELETE clock ;;
  mock-reset) mock_control POST reset ;;
  demo-concurrency) compose exec -T api python - < scripts/demo_concurrency.py ;;
  pre-commit-install) pre-commit install ;;
  pre-commit-run) pre-commit run --all-files ;;
  *) py "$task" "$msg" ;;
esac
