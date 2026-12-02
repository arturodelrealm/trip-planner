# Task runner for Windows PowerShell. Only Docker is required on the host.
# Usage: .\tasks.ps1 <task> [-Msg "message"]
param(
    [Parameter(Position = 0)]
    [string]$Task = "help",

    [Parameter(Position = 1)]
    [string]$Msg = "describe the change"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Invoke-Compose {
    param([string[]]$ComposeArgs)
    & docker compose @ComposeArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

function Invoke-Python {
    param([string[]]$TaskArgs)
    Invoke-Compose (@("--profile", "tools", "run", "--rm", "-T", "python-tools", "bash", "scripts/in-container.sh") + $TaskArgs)
}

function Invoke-Node {
    param([string]$Command)
    if (-not (Test-Path "src/frontend/package.json")) {
        Write-Host "src/frontend is not bootstrapped yet (no package.json); skipping."
        return
    }
    Invoke-Compose @("--profile", "tools", "run", "--rm", "-T", "node-tools", "sh", "-c", "npm install --no-audit --no-fund && $Command")
}

switch ($Task) {
    "help" {
        Write-Host "Usage: make <task>  |  ./task.sh <task>  |  .\tasks.ps1 <task>"
        Write-Host ""
        Write-Host "Run:        up, down, reset (drops volumes), logs, shell"
        Write-Host "Database:   migrate, makemigration -Msg '...', check-migrations"
        Write-Host "Checks:     check (everything), contract-unchanged, format, format-check, lint,"
        Write-Host "            typecheck, lint-imports"
        Write-Host "Tests:      test, test-mock, contract-test"
        Write-Host "Frontend:   lint-frontend, format-frontend, format-check-frontend,"
        Write-Host "            build-frontend, test-frontend"
        Write-Host "Evals:      eval (deterministic, free), eval-llm (needs LLM_API_KEY, costs money)"
        Write-Host "Git hooks:  pre-commit-install, pre-commit-run"
    }
    "up" { Invoke-Compose @("up", "--build") }
    "down" { Invoke-Compose @("down") }
    "reset" { Invoke-Compose @("down", "-v") }
    "logs" { Invoke-Compose @("logs", "-f") }
    "shell" { Invoke-Compose @("--profile", "tools", "run", "--rm", "python-tools", "bash") }
    "lint-frontend" { Invoke-Node "npm run lint" }
    "format-frontend" { Invoke-Node "npm run format" }
    "format-check-frontend" { Invoke-Node "npm run format:check" }
    "build-frontend" { Invoke-Node "npm run build" }
    "test-frontend" { Invoke-Node "npm test" }
    "check" {
        Invoke-Python @("check-python")
        foreach ($c in @("npm run lint", "npm run format:check", "npm run build", "npm test")) { Invoke-Node $c }
    }
    "pre-commit-install" {
        & pre-commit install
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    "pre-commit-run" {
        & pre-commit run --all-files
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    default { Invoke-Python @($Task, $Msg) }
}
