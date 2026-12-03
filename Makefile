MSG ?= describe the change

TASKS := help up down reset logs shell migrate makemigration check-migrations \
	check contract-unchanged format format-check lint typecheck lint-imports \
	test test-mock contract-test eval eval-llm \
	mock-state mock-clock mock-clock-reset mock-reset \
	lint-frontend format-frontend format-check-frontend build-frontend test-frontend \
	pre-commit-install pre-commit-run

.PHONY: $(TASKS)
.DEFAULT_GOAL := help

ifeq ($(OS),Windows_NT)
$(TASKS):
	powershell -NoProfile -ExecutionPolicy Bypass -File ./tasks.ps1 $@ -Msg "$(MSG)"
else
$(TASKS):
	./task.sh $@ "$(MSG)"
endif
