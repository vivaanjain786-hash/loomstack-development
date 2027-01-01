# Quick environment health check for LoomStack ERP (backend, web, Flutter, Android).
$ErrorActionPreference = "Continue"
$RepoRoot = Split-Path -Parent $PSScriptRoot
if (Test-Path (Join-Path $PSScriptRoot "use-dev-env.ps1")) {
    . (Join-Path $PSScriptRoot "use-dev-env.ps1")
}

Write-Host "`n=== Disk Space ===" -ForegroundColor Yellow
Get-PSDrive C, D | ForEach-Object { "$($_.Name): Free=$([math]::Round($_.Free/1GB,2))GB" }

Write-Host "`n=== Java ===" -ForegroundColor Yellow
java -version 2>&1
javac -version 2>&1

Write-Host "`n=== Node / npm ===" -ForegroundColor Yellow
node -v; npm -v

Write-Host "`n=== Flutter / Dart ===" -ForegroundColor Yellow
flutter --version 2>&1
dart --version 2>&1

Write-Host "`n=== Android ADB ===" -ForegroundColor Yellow
adb version 2>&1

Write-Host "`n=== Backend Manifest ===" -ForegroundColor Yellow
& (Join-Path $RepoRoot "backend\.venv\Scripts\python.exe") (Join-Path $RepoRoot "backend\scripts\migration_runner.py") validate
