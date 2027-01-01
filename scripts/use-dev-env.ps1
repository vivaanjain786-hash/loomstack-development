# Configure LoomStack development toolchains on D: (protects low-space C: drive)
# Dot-source in PowerShell:  . .\scripts\use-dev-env.ps1

$jdkDir = Get-ChildItem -Path "D:\DevTools\jdk" -Directory -ErrorAction SilentlyContinue |
    Where-Object { Test-Path (Join-Path $_.FullName "bin\javac.exe") } |
    Select-Object -First 1

if ($jdkDir) {
    $env:JAVA_HOME = $jdkDir.FullName
    $env:PATH = "$($jdkDir.FullName)\bin;$env:PATH"
}
if (Test-Path "D:\DevTools\flutter\bin") {
    $env:FLUTTER_ROOT = "D:\DevTools\flutter"
    $env:PATH = "D:\DevTools\flutter\bin;$env:PATH"
}
if (Test-Path "D:\DevTools\android-sdk") {
    $env:ANDROID_HOME = "D:\DevTools\android-sdk"
    $env:ANDROID_SDK_ROOT = "D:\DevTools\android-sdk"
    $env:PATH = "D:\DevTools\android-sdk\cmdline-tools\latest\bin;D:\DevTools\android-sdk\platform-tools;$env:PATH"
}
$env:GRADLE_USER_HOME = "D:\DevTools\gradle-home"
$env:PUB_CACHE = "D:\DevTools\pub-cache"
$env:ANDROID_USER_HOME = "D:\DevTools\android-home\.android"
$env:TEMP = "D:\DevTools\temp"
$env:TMP = "D:\DevTools\temp"
$env:JAVA_TOOL_OPTIONS = "-Djava.io.tmpdir=D:\DevTools\temp -Duser.home=D:\DevTools\android-home"

Write-Host "JAVA_HOME        = $env:JAVA_HOME" -ForegroundColor Cyan
Write-Host "ANDROID_HOME     = $env:ANDROID_HOME" -ForegroundColor Cyan
Write-Host "FLUTTER_ROOT     = $env:FLUTTER_ROOT" -ForegroundColor Cyan
Write-Host "GRADLE_USER_HOME = $env:GRADLE_USER_HOME" -ForegroundColor Cyan
Write-Host "PUB_CACHE        = $env:PUB_CACHE" -ForegroundColor Cyan
