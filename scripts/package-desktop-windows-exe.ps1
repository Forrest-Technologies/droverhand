param(
    [Parameter(Mandatory = $true)][string] $PublishDirectory,
    [Parameter(Mandatory = $true)][string] $OutputDirectory,
    [Parameter(Mandatory = $true)][string] $Version,
    [Parameter(Mandatory = $true)][ValidateSet("x64", "arm64")][string] $Architecture,
    [string] $Status = "unsigned"
)

$ErrorActionPreference = "Stop"

# Pinned Inno Setup release. The installer is downloaded from the official GitHub release and refused
# unless its SHA-256 matches. To bump: change all three values together after hashing the new file.
$innoVersion = "6.7.4"
$innoUrl = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe"
$innoSha256 = "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c"

if ($Version -notmatch '^(?<Base>[0-9]+\.[0-9]+\.[0-9]+)(-preview\.(?<Preview>[0-9]+))?$') {
    throw "Version must have the form 1.2.3 or 1.2.3-preview.1."
}
$baseVersion = $Matches.Base
$previewVersion = $Matches.Preview
$versionParts = $baseVersion.Split('.') | ForEach-Object { [int] $_ }
$revision = if ($previewVersion) { [int] $previewVersion } else { 65535 }
if (@($versionParts | Where-Object { $_ -gt 65535 }).Count -gt 0 -or ($previewVersion -and $revision -gt 65534)) {
    throw "Each installer version part must fit the operating system version format."
}
$fileVersion = "$baseVersion.$revision"

if ($Status -notmatch '^[A-Za-z0-9]+$') {
    throw "Status must be alphanumeric."
}

$executable = Join-Path $PublishDirectory "Drover.Native.exe"
if (-not (Test-Path $executable -PathType Leaf)) {
    throw "The publish directory does not contain Drover.Native.exe."
}
$publishFull = (Resolve-Path $PublishDirectory).Path
$iconSource = (Resolve-Path "src/Shared/Web/icon-512.png").Path

# Inno Setup 6 names the 64-bit install modes by architecture identifier.
$architectureIdentifier = if ($Architecture -eq "arm64") { "arm64" } else { "x64compatible" }
$baseName = "drover-windows-$Architecture-$Version-$Status"

$temporary = Join-Path ([System.IO.Path]::GetTempPath()) "drover-exe-$([guid]::NewGuid())"
New-Item $temporary -ItemType Directory | Out-Null
try {
    # Fetch and verify Inno Setup. Fail closed on any checksum mismatch.
    $innoInstaller = Join-Path $temporary "innosetup-$innoVersion.exe"
    Invoke-WebRequest -Uri $innoUrl -OutFile $innoInstaller -UseBasicParsing
    $actualHash = (Get-FileHash $innoInstaller -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $innoSha256) {
        throw "Inno Setup installer checksum mismatch. Expected $innoSha256 but got $actualHash."
    }
    $innoRoot = Join-Path $temporary "inno"
    $install = Start-Process $innoInstaller -ArgumentList @(
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/CURRENTUSER", "/DIR=`"$innoRoot`""
    ) -Wait -PassThru
    if ($install.ExitCode -ne 0) {
        throw "Inno Setup installation failed with exit code $($install.ExitCode)."
    }
    $compiler = Join-Path $innoRoot "ISCC.exe"
    if (-not (Test-Path $compiler -PathType Leaf)) {
        throw "ISCC.exe was not found after installing Inno Setup."
    }

    # Build a multi-size .ico (PNG frames) from the 512 px app icon.
    Add-Type -AssemblyName System.Drawing
    $iconPath = Join-Path $temporary "drover.ico"
    $sourceImage = [System.Drawing.Image]::FromFile($iconSource)
    try {
        $frames = @()
        foreach ($size in @(32, 48, 256)) {
            $bitmap = New-Object System.Drawing.Bitmap($size, $size)
            try {
                $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
                try {
                    $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
                    $graphics.DrawImage($sourceImage, 0, 0, $size, $size)
                }
                finally {
                    $graphics.Dispose()
                }
                $memory = New-Object System.IO.MemoryStream
                try {
                    $bitmap.Save($memory, [System.Drawing.Imaging.ImageFormat]::Png)
                    $frames += , @{ Size = $size; Bytes = $memory.ToArray() }
                }
                finally {
                    $memory.Dispose()
                }
            }
            finally {
                $bitmap.Dispose()
            }
        }
    }
    finally {
        $sourceImage.Dispose()
    }
    $iconStream = [System.IO.File]::Create($iconPath)
    try {
        $writer = New-Object System.IO.BinaryWriter($iconStream)
        $writer.Write([uint16] 0)
        $writer.Write([uint16] 1)
        $writer.Write([uint16] $frames.Count)
        $offset = 6 + 16 * $frames.Count
        foreach ($frame in $frames) {
            $dimension = if ($frame.Size -ge 256) { 0 } else { $frame.Size }
            $writer.Write([byte] $dimension)
            $writer.Write([byte] $dimension)
            $writer.Write([byte] 0)
            $writer.Write([byte] 0)
            $writer.Write([uint16] 1)
            $writer.Write([uint16] 32)
            $writer.Write([uint32] $frame.Bytes.Length)
            $writer.Write([uint32] $offset)
            $offset += $frame.Bytes.Length
        }
        foreach ($frame in $frames) {
            $writer.Write($frame.Bytes)
        }
        $writer.Flush()
    }
    finally {
        $iconStream.Dispose()
    }

    New-Item $OutputDirectory -ItemType Directory -Force | Out-Null
    $outputFull = (Resolve-Path $OutputDirectory).Path
    $script = @"
[Setup]
AppId={{6D1F5B0E-3B7A-4E0B-9C0A-5E7B1C4A9D21}
AppName=DroverHand
AppVersion=$Version
AppPublisher=Forrest Technologies
VersionInfoVersion=$fileVersion
VersionInfoDescription=DroverHand installer
DefaultDirName={autopf}\DroverHand
DefaultGroupName=DroverHand
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=$architectureIdentifier
ArchitecturesInstallIn64BitMode=$architectureIdentifier
SetupIconFile=$iconPath
UninstallDisplayIcon={app}\Drover.Native.exe
OutputDir=$outputFull
OutputBaseFilename=$baseName
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "$publishFull\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\DroverHand"; Filename: "{app}\Drover.Native.exe"

[Run]
Filename: "{app}\Drover.Native.exe"; Description: "Launch DroverHand"; Flags: nowait postinstall skipifsilent
"@
    $scriptPath = Join-Path $temporary "drover.iss"
    Set-Content $scriptPath $script -Encoding utf8
    & $compiler "/Qp" $scriptPath
    if ($LASTEXITCODE -ne 0) {
        throw "ISCC failed with exit code $LASTEXITCODE."
    }
    $package = Join-Path $outputFull "$baseName.exe"
    if (-not (Test-Path $package -PathType Leaf)) {
        throw "The installer was not produced."
    }
    Write-Output $package
}
finally {
    Remove-Item $temporary -Recurse -Force -ErrorAction SilentlyContinue
}
