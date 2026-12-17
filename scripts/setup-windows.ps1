# UNTESTED DRAFT. Workshop helper for Windows 10/11: install 0 A.D. 0.28.0 (R28)
# and, optionally, fetch one arena match replay into the replays folder.
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1
#   $env:ARENA_URL="https://<host>"; $env:TEAM_KEY="..."; powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1 -Match R1-M1
#
# The replay endpoint (/api/replays/<match>.zip) is planned, not built yet.
# See docs/WORKSHOP_READINESS.md section 3.4. Replays path below is unverified.
param([string]$Match = "")
$ErrorActionPreference = "Stop"
$Want = "0.28.0"
$Replays = Join-Path $env:USERPROFILE "Documents\My Games\0ad\replays\$Want"

$installed = Get-ChildItem "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*", "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*", "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*" -ErrorAction SilentlyContinue |
  Get-ItemProperty | Where-Object { $_.DisplayName -like "0 A.D.*" } | Select-Object -First 1

if ($installed) {
  Write-Host "Found $($installed.DisplayName) $($installed.DisplayVersion). Need $Want."
} else {
  Write-Host "0 A.D. not found. Download the $Want installer from https://play0ad.com/download/win/"
  Start-Process "https://play0ad.com/download/win/"
  exit 1
}

New-Item -ItemType Directory -Force -Path $Replays | Out-Null
Write-Host "Replays folder: $Replays"

if ($Match) {
  if (-not $env:ARENA_URL -or -not $env:TEAM_KEY) { throw "set ARENA_URL and TEAM_KEY" }
  $zip = Join-Path $env:TEMP "arena-$Match.zip"
  Invoke-WebRequest -Uri "$($env:ARENA_URL)/api/replays/$Match.zip" -Headers @{ "X-Team-Key" = $env:TEAM_KEY } -OutFile $zip
  Expand-Archive -Force -Path $zip -DestinationPath (Join-Path $Replays "arena-$Match")
  Remove-Item $zip
  Write-Host "Replay installed. In 0 A.D.: Main menu > Replays > arena-$Match"
}
