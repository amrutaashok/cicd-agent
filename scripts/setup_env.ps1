# Milestone 1 — Environment Setup Script (PowerShell)
# Run this once to set up the Python virtual environment and install dependencies.
#
# NOTE: OneDrive syncing locks .exe files inside the workspace, so the venv is
# created in $env:TEMP instead. Set $VenvPath below to override.
#
# Usage:
#   .\scripts\setup_env.ps1

param(
    [string]$VenvPath = "$env:TEMP\cicd_agent_venv"
)

$ProjectRoot = Split-Path -Parent $PSScriptRoot

Write-Host "=== Self-Healing CI/CD Agent — Environment Setup ===" -ForegroundColor Cyan
Write-Host "Project : $ProjectRoot" -ForegroundColor Gray
Write-Host "Venv    : $VenvPath" -ForegroundColor Gray

# 1. Create virtual environment
if (-Not (Test-Path $VenvPath)) {
    Write-Host "Creating virtual environment at $VenvPath ..." -ForegroundColor Yellow
    python -m venv $VenvPath
} else {
    Write-Host "Virtual environment already exists." -ForegroundColor Green
}

# 2. Upgrade pip
Write-Host "Upgrading pip..." -ForegroundColor Yellow
& "$VenvPath\Scripts\pip.exe" install --upgrade pip --quiet

# 3. Install pydantic-settings and core deps
Write-Host "Installing dependencies..." -ForegroundColor Yellow
& "$VenvPath\Scripts\pip.exe" install pydantic-settings --quiet
& "$VenvPath\Scripts\pip.exe" install -e "$ProjectRoot[dev]" --quiet

# 4. Copy .env.example → .env if not already present
if (-Not (Test-Path "$ProjectRoot\.env")) {
    Copy-Item "$ProjectRoot\.env.example" "$ProjectRoot\.env"
    Write-Host ".env created from .env.example — edit it with your credentials." -ForegroundColor Yellow
} else {
    Write-Host ".env already exists." -ForegroundColor Green
}

Write-Host ""
Write-Host "=== Setup complete ===" -ForegroundColor Green
Write-Host "Next steps:" -ForegroundColor Cyan
Write-Host "  1. Edit .env with your API keys and system URLs"
Write-Host "  2. Start local services: docker compose -f infra/docker-compose.yml up -d"
Write-Host "  3. Set PYTHONPATH and run connectivity check:"
Write-Host "       `$env:PYTHONPATH = '$ProjectRoot\src'"
Write-Host "       & '$VenvPath\Scripts\python.exe' -m cicd_agent check-connectivity"
Write-Host "  4. Run tests:"
Write-Host "       & '$VenvPath\Scripts\pytest.exe' '$ProjectRoot\tests'"
