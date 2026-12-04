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

# Control calls run inside the provider-mock container, so they need no host tools.
function Invoke-MockControl {
    param([string[]]$ControlArgs)
    Invoke-Compose (@("exec", "-T", "provider-mock", "python", "-c", 'import json,sys,urllib.request as u; m,p,x=(sys.argv[1:]+[''''])[:3]; b=json.dumps({''advanceMinutes'': float(x)}).encode() if x else None; r=u.Request(''http://localhost:4010/_control/''+p, data=b, method=m, headers={''Content-Type'': ''application/json''}); print(json.dumps(json.load(u.urlopen(r)), indent=2))') + $ControlArgs)
}

function Get-Minutes {
    param([string]$Value)
    if ($Value -match '^[0-9]+([.][0-9]+)?$') { return $Value }
    return "15"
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
        Write-Host "Mock:       mock-state, mock-clock -Msg <minutes>, mock-clock-reset, mock-reset"
        Write-Host "Frontend:   lint-frontend, format-frontend, format-check-frontend,"
        Write-Host "            build-frontend, test-frontend"
        Write-Host "Demo:       demo-concurrency (simultaneous requests against the running stack)"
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
    "mock-state" { Invoke-MockControl @("GET", "state") }
    "mock-clock" { Invoke-MockControl @("POST", "clock", (Get-Minutes $Msg)) }
    "mock-clock-reset" { Invoke-MockControl @("DELETE", "clock") }
    "mock-reset" { Invoke-MockControl @("POST", "reset") }
    "demo-concurrency" {
        Get-Content scripts/demo_concurrency.py -Raw | docker compose exec -T api python -
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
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
