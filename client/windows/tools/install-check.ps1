# Installs the app the way a person would, walks through it, and removes it again.
param([Parameter(Mandatory)][string]$Installer, [Parameter(Mandatory)][string]$Pictures)
$ErrorActionPreference = 'Stop'
if (!$env:CI) { throw 'Run this in a disposable Windows account with CI=1.' }

function Start-Quiet([string]$Program, [string]$What) {
    $done = Start-Process $Program '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -PassThru -Wait
    if ($done.ExitCode) { throw "$What failed with $($done.ExitCode)." }
}

$folder = Join-Path $env:LOCALAPPDATA 'Programs\DroverHand'
$scheme = 'HKCU:\Software\Classes\com.forresttechnologies.drover.client'
Start-Quiet (Resolve-Path $Installer) 'Installing'
foreach ($path in "$folder\DroverHand.exe", "$folder\Desktop\DroverHandDesktop.exe", "$folder\THIRD-PARTY-NOTICES.txt",
    "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\DroverHand.lnk", "$env:APPDATA\Microsoft\Windows\SendTo\DroverHand.lnk", $scheme) {
    if (!(Test-Path $path)) { throw "The installer left out $path." }
}
# Installing again is how a person updates.
Start-Quiet (Resolve-Path $Installer) 'Updating'

# An open app is never replaced under the person using it.
$open = Start-Process "$folder\DroverHand.exe" -PassThru
Start-Sleep -Seconds 5
$refused = Start-Process (Resolve-Path $Installer) '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -PassThru -Wait
if (!$refused.ExitCode -or $open.HasExited) { throw 'The installer replaced an open app.' }
Stop-Process $open
$open.WaitForExit()

& (Join-Path $PSScriptRoot 'journey.ps1') -Stage $folder -Pictures $Pictures -Mode light -Screen
# Both run, so one failure does not hide another.
$problems = foreach ($check in 'features', 'voice') {
    try { & (Join-Path $PSScriptRoot "$check.ps1") -Stage $folder -Pictures $Pictures | Out-Host } catch { "$check`: $_" }
}
if ($problems) { throw ($problems -join "`n") }
# This one leaves the computer paired, so removing the app has a pairing to remove.
& (Join-Path $PSScriptRoot 'journey.ps1') -Stage $folder -Pictures $Pictures -Mode dark -Paired
# As it is when a person removes the app while its notifications are on.
$startup = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
Set-ItemProperty $startup DroverHand "`"$folder\DroverHand.exe`" --background"

Start-Quiet (Get-ChildItem $folder 'unins*.exe' | Select-Object -First 1).FullName 'Removing'
foreach ($path in "$folder\DroverHand.exe", $scheme, "$env:LOCALAPPDATA\DroverHand", 'HKCU:\Software\Forrest Technologies\DroverHand') { if (Test-Path $path) { throw "Removing left $path behind." } }
if ((Get-ItemProperty $startup).DroverHand) { throw 'Removing left the app in the startup list.' }
Write-Output 'Install, update, use and removal passed.'
