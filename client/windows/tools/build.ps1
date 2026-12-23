# Builds DroverHand for one processor family and stages every file the installer ships.
param(
    [Parameter(Mandatory)][ValidateSet('x64', 'arm64')][string]$Architecture,
    [string]$Version = '0.1.0',
    # CPython 3.13 of the same processor family. Its files ship with the desktop control program.
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$root = Split-Path $PSScriptRoot
$stage = Join-Path $root "dist\$Architecture"
$platform = @{ x64 = 'x64'; arm64 = 'ARM64' }[$Architecture]
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$msbuild = & $vswhere -latest -version '[18,19)' -requires Microsoft.Component.MSBuild -find 'MSBuild\**\Bin\MSBuild.exe' |
    Select-Object -First 1
if (!$msbuild) { throw 'Install Visual Studio 2026 with the C++ desktop tools.' }

if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
$solution = Join-Path $root 'app\DroverHand.sln'
$options = "/p:Configuration=Release", "/p:Platform=$platform", "/p:DroverVersion=$Version", '/m', '/nologo', '/v:minimal'
& $msbuild $solution '/t:Restore' '/p:RestorePackagesConfig=true' @options
& $Python (Join-Path $PSScriptRoot 'packages.py')
& $msbuild $solution "/bl:$root\dist\$Architecture.binlog" @options

$output = Get-ChildItem (Join-Path $root 'app') -Recurse -Filter DroverHand.exe |
    Where-Object FullName -Match "\\$platform\\Release\\" | Select-Object -First 1
if (!$output) { throw 'The build produced no program.' }
New-Item $stage -ItemType Directory -Force | Out-Null
Copy-Item (Join-Path $output.DirectoryName '*') $stage -Recurse -Exclude '*.pdb', '*.lib', '*.exp', '*.ilk', '*.winmd', '*.iobj', '*.ipdb'
node (Join-Path $root 'bundle.cjs') (Join-Path $stage 'Bundle\index.windows.bundle')

$tools = @{ x64 = 'amd64'; arm64 = 'amd64_arm64' }[$Architecture]
$vcvars = & $vswhere -latest -version '[18,19)' -find 'VC\Auxiliary\Build\vcvarsall.bat' | Select-Object -First 1
$script = Join-Path $root 'desktop\build.py'
# Computers without the Visual C++ runtime still start the app.
$runtime = & $vswhere -latest -version '[18,19)' -find "VC\Redist\MSVC\*\$Architecture\Microsoft.VC*.CRT\*.dll"
if (!$runtime) { throw 'Install the Visual C++ redistributable files.' }
Copy-Item $runtime $stage -Force
cmd /d /c "call `"$vcvars`" $tools && `"$Python`" `"$script`" `"$(Join-Path $stage 'Desktop')`""
& $Python (Join-Path $PSScriptRoot 'notices.py') $stage
Write-Output $stage
