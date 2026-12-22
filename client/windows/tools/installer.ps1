# Packs a staged app into its installer and writes the checksum beside it.
param(
    [Parameter(Mandatory)][ValidateSet('x64', 'arm64')][string]$Architecture,
    [string]$Version = '0.1.0'
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$root = Split-Path $PSScriptRoot
$output = Join-Path $root 'dist\installers'
$compiler = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
if (!(Test-Path $compiler)) { throw 'Install Inno Setup 6.' }
& $compiler /Q "/DStage=$root\dist\$Architecture" "/DOutput=$output" "/DArchitecture=$Architecture" "/DVersion=$Version" (Join-Path $root 'installer\DroverHand.iss')

$name = "DroverHand-Windows-$Architecture.exe"
$hash = (Get-FileHash (Join-Path $output $name) -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText((Join-Path $output "$name.sha256"), "$hash  $name`n")
Write-Output (Join-Path $output $name)
