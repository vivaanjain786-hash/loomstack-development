# Start the LoomStack Flask API bound to 0.0.0.0:5000 for local web + Wi-Fi mobile testing.
# Never exposes PostgreSQL directly to mobile devices.
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $RepoRoot "backend")

$env:FLASK_APP = "wsgi:app"
$env:FLASK_DEBUG = "1"
Write-Host "Starting LoomStack Flask backend on http://0.0.0.0:5000 (uses backend/.env)..." -ForegroundColor Cyan
.\.venv\Scripts\python.exe -m flask run --host=0.0.0.0 --port=5000
