# Starts the staged app, waits for the first screen and saves a picture of its window.
param([Parameter(Mandatory)][string]$Stage, [Parameter(Mandatory)][string]$Picture)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing, UIAutomationClient, UIAutomationTypes
Add-Type -Namespace Drover -Name Native -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr window, IntPtr target, uint flags);
[DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr window, out Rect bounds);
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
public struct Rect { public int Left, Top, Right, Bottom; }
'@
[Drover.Native]::SetProcessDPIAware() | Out-Null

$log = "$Picture.log"
$env:DROVER_LOG = [IO.Path]::GetFullPath($log)
$ready = 'Edit: |Button: (?!Close|Minimize|Maximize|Restore)'
$app = Start-Process (Join-Path $Stage 'DroverHand.exe') -PassThru
try {
    $names = @()
    $window = $null
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline -and !($names -match $ready)) {
        Start-Sleep -Milliseconds 500
        if ($app.HasExited) { throw "DroverHand exited with $('0x{0:X8}' -f $app.ExitCode)." }
        $match = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ProcessIdProperty, $app.Id)
        $window = [Windows.Automation.AutomationElement]::RootElement.FindFirst('Children', $match)
        if (!$window) { continue }
        $names = @($window.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition) |
            ForEach-Object { "$($_.Current.ControlType.ProgrammaticName): $($_.Current.Name)" } | Where-Object { $_ -notmatch ': $' })
    }
    $names | Select-Object -First 60 | Write-Output
    if (!$window) { throw 'The app opened no window.' }
    Start-Sleep -Seconds 2
    $handle = [IntPtr]$window.Current.NativeWindowHandle
    $bounds = [Drover.Native+Rect]::new()
    [Drover.Native]::GetWindowRect($handle, [ref]$bounds) | Out-Null
    $bitmap = [Drawing.Bitmap]::new($bounds.Right - $bounds.Left, $bounds.Bottom - $bounds.Top)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $target = $graphics.GetHdc()
    # Flag 2 includes content that the graphics card composes.
    [Drover.Native]::PrintWindow($handle, $target, 2) | Out-Null
    $graphics.ReleaseHdc($target)
    $bitmap.Save($Picture)
    if (!($names -match $ready)) { throw 'The first screen did not appear.' }
}
finally {
    if (!$app.HasExited) { Stop-Process $app -Force }
    if (Test-Path $log) { Get-Content $log -Tail 40 | Write-Output }
}
