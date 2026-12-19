# Offline source-side adapter. The serving image does not contain this tool.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$FrameworkDirectory,
    [Parameter(Mandatory)][string]$KeyDirectory,
    [string]$CertificatePath,
    [string]$PrivateKeyPath,
    [switch]$CreateTestKey
)

$ErrorActionPreference = 'Stop'
try {
    if (-not [Console]::IsInputRedirected -or -not [Console]::IsOutputRedirected) { exit 2 }
    [void][System.Reflection.Assembly]::LoadFrom(
        (Join-Path $FrameworkDirectory 'Microsoft.AspNetCore.DataProtection.Extensions.dll'))
    [void][System.Reflection.Assembly]::LoadFrom(
        (Join-Path $FrameworkDirectory 'Microsoft.AspNetCore.DataProtection.dll'))
    $configure = [Action[Microsoft.AspNetCore.DataProtection.IDataProtectionBuilder]]{
        param($Builder)
        [void][Microsoft.AspNetCore.DataProtection.DataProtectionBuilderExtensions]::SetApplicationName($Builder, 'Drover')
        if (-not $CreateTestKey) {
            [void][Microsoft.AspNetCore.DataProtection.DataProtectionBuilderExtensions]::DisableAutomaticKeyGeneration($Builder)
        }
    }
    $directory = [IO.DirectoryInfo]::new($KeyDirectory)
    if (-not $directory.Exists) { exit 2 }
    if ($CreateTestKey -and $directory.GetFileSystemInfos().Count -ne 0) { exit 2 }
    if ($CertificatePath) {
        if (-not $PrivateKeyPath) { $PrivateKeyPath = $CertificatePath }
        $certificate = [Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPemFile(
            $CertificatePath, $PrivateKeyPath)
        $provider = [Microsoft.AspNetCore.DataProtection.DataProtectionProvider]::Create(
            $directory, $configure, $certificate)
    } else {
        $provider = [Microsoft.AspNetCore.DataProtection.DataProtectionProvider]::Create($directory, $configure)
    }
    $inputStream = [IO.BinaryReader]::new([Console]::OpenStandardInput())
    $outputStream = [IO.BinaryWriter]::new([Console]::OpenStandardOutput())
    while ($true) {
        $mode = $inputStream.ReadByte()
        if ($mode -eq 0) { exit 0 }
        $space = [Guid]::new($inputStream.ReadBytes(16))
        $identifier = [Guid]::new($inputStream.ReadBytes(16))
        $size = $inputStream.ReadInt32()
        if ($size -lt 1 -or $size -gt 8388608) { exit 2 }
        $data = $inputStream.ReadBytes($size)
        if ($data.Length -ne $size) { exit 2 }
        if ($mode -in 3,4) {
            $protector = $provider.CreateProtector("Drover.Push.WebPushKeys.v1")
            $mode -= 2
        } else {
            $protector = $provider.CreateProtector("Drover.Secrets.v1 / $space / $identifier")
        }
        if ($mode -eq 1) {
            $answer = $protector.Unprotect($data)
        } elseif ($mode -eq 2) {
            $answer = $protector.Protect($data)
        } else { exit 2 }
        $outputStream.Write([int]$answer.Length)
        $outputStream.Write([byte[]]$answer)
        $outputStream.Flush()
        [Array]::Clear($data)
        [Array]::Clear($answer)
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.GetType().Name)
    exit 1
}
