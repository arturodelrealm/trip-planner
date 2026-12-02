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
- A failing import-linter contract means a design problem; do not weaken the contract
- Layers that are not bootstrapped yet are skipped; the task runner says so
- Shell scripts must keep LF line endings (`.gitattributes` enforces it)
