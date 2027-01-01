# Start the LoomStack Next.js management dashboard on http://localhost:3000.
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $RepoRoot "web")

if (-not $env:LOOMSTACK_API_URL) {
    $env:LOOMSTACK_API_URL = "http://localhost:5000"
}
Write-Host "Starting LoomStack Next.js dashboard (API: $env:LOOMSTACK_API_URL)..." -ForegroundColor Cyan
npm run dev
