# Quality checks

Target names in the [Makefile](../../Makefile) are the source of truth. Use `make <target>`, or `./task.sh <target>` (Git Bash) / `.\tasks.ps1 <target>` (PowerShell). Checks run in Docker; do not use host `pip` or `npm`.

| Area | Targets |
|---|---|
| Everything | `check` |
| Backend | `format-check`, `lint`, `typecheck`, `lint-imports`, `test` |
| Provider mock | `test-mock`, `contract-test` |
| Frontend | `lint-frontend`, `format-check-frontend`, `build-frontend`, `test-frontend` |
| Evaluations | `eval` (free), `eval-llm` (needs `LLM_API_KEY`, costs money; run only when asked) |

- Run the checks for every layer you touched before reporting work as done; `make format` fixes formatting
- While iterating, run a subset of backend tests with `PYTEST_ARGS` (paths relative to `src/backend`), for example `make test PYTEST_ARGS='tests/test_auth.py -x'`; run the full `test` before reporting work as done
- A failing import-linter contract means a design problem; do not weaken the contract
- Layers that are not bootstrapped yet are skipped; the task runner says so
- Shell scripts must keep LF line endings (`.gitattributes` enforces it)
