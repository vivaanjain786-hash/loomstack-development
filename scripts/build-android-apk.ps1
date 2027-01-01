# Build the LoomStack Android debug APK configured for local Wi-Fi testing.
param(
    [string]$ApiBaseUrl = ""
)
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "use-dev-env.ps1")

if (-not $ApiBaseUrl) {
    $lanIp = (Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.InterfaceAlias -notlike '*Loopback*' -and $_.IPAddress -like '192.168.*' } |
        Select-Object -First 1 -ExpandProperty IPAddress)
    if (-not $lanIp) { $lanIp = "10.0.2.2" }
    $ApiBaseUrl = "http://${lanIp}:5000"
}

Set-Location (Join-Path $RepoRoot "mobile")
Write-Host "Building LoomStack debug APK with API_BASE_URL=$ApiBaseUrl" -ForegroundColor Cyan
flutter pub get
flutter analyze --no-fatal-infos
flutter test
flutter build apk --debug --dart-define=API_BASE_URL=$ApiBaseUrl
$apk = Join-Path $RepoRoot "mobile\build\app\outputs\flutter-apk\app-debug.apk"
if (Test-Path $apk) {
    $hash = (Get-FileHash -Algorithm SHA256 $apk).Hash
    $sizeMb = [math]::Round((Get-Item $apk).Length / 1MB, 2)
    Write-Host "APK ready: $apk ($sizeMb MB)" -ForegroundColor Green
    Write-Host "SHA256:    $hash" -ForegroundColor Green
}
