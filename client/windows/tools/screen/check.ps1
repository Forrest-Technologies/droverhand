# Uses a small window through the pinned screen driver, on this computer's own desktop. Takes two
# minutes. It builds the window with Visual Studio and runs the desktop control code of a built app.
param(
    [Parameter(Mandatory)][ValidateSet('x64', 'arm64')][string]$Architecture,
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

& (Join-Path $PSScriptRoot '..\clear-desktop.ps1')
$desktop = Resolve-Path (Join-Path $PSScriptRoot "..\..\dist\$Architecture\Desktop")
$out = New-Item (Join-Path ([IO.Path]::GetTempPath()) "drover-screen-$PID") -ItemType Directory
try {
    $tools = @{ x64 = 'amd64'; arm64 = 'amd64_arm64' }[$Architecture]
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    $vcvars = & $vswhere -latest -version '[18,19)' -find 'VC\Auxiliary\Build\vcvarsall.bat' | Select-Object -First 1
    $source = Join-Path $PSScriptRoot 'Fixture.cpp'
    $libraries = 'user32.lib gdi32.lib comctl32.lib shell32.lib'
    # Without the manifest Windows gives the old controls, which bots meet less often.
    $manifest = "/MANIFEST:EMBED `"/MANIFESTDEPENDENCY:type='win32' name='Microsoft.Windows.Common-Controls' version='6.0.0.0' processorArchitecture='*' publicKeyToken='6595b64144ccf1df' language='*'`""
    cmd /d /c "call `"$vcvars`" $tools >nul && cl /nologo /std:c++20 /utf-8 /W4 /WX /EHsc /O1 /MT `"/Fo$out\\`" `"/Fe$out\Fixture.exe`" `"$source`" $libraries /link /SUBSYSTEM:WINDOWS $manifest"
    $env:PYTHONPATH = "$desktop;$desktop\packages"
    $env:PYTHONIOENCODING = 'utf-8'
    & $Python -B (Join-Path $PSScriptRoot 'check.py') "$out\Fixture.exe" "$out\log.txt" "$out\driver"
} finally {
    # The driver can hold its program file for a moment after it ends.
    Remove-Item $out -Recurse -Force -ErrorAction SilentlyContinue
}
