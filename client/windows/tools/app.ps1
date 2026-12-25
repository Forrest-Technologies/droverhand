# What the checks share: the app's windows as assistive software sees them, a real mouse and
# keyboard, and the sample server. A script sets $Stage, $Pictures, $Mode and $Port, then loads this.
$ErrorActionPreference = 'Stop'
# The app keeps its sign-in and pairing in the Windows account, so this never runs on a person's own.
if ($env:CI -notin '1', 'true') { throw 'Run this in a disposable Windows account with CI=1.' }
Add-Type -AssemblyName System.Drawing, UIAutomationClient, UIAutomationTypes, System.Windows.Forms
Add-Type -Namespace Drover -Name Native -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr window, IntPtr target, uint flags);
[DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr window, out Rect bounds);
[DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr window, int x, int y, int width, int height, bool paint);
[DllImport("user32.dll")] public static extern bool PostMessageW(IntPtr window, uint message, IntPtr word, IntPtr data);
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
[DllImport("user32.dll")] public static extern void mouse_event(uint flags, int x, int y, int data, UIntPtr extra);
[DllImport("user32.dll")] public static extern void keybd_event(byte key, byte scan, uint flags, UIntPtr extra);
[DllImport("user32.dll")] public static extern bool SystemParametersInfoW(uint action, uint value, IntPtr data, uint flags);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindowW(string kind, string title);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessageW(IntPtr window, uint message, IntPtr word, string text);
[DllImport("kernel32.dll")] public static extern IntPtr GlobalAlloc(uint flags, UIntPtr size);
[DllImport("kernel32.dll")] public static extern IntPtr GlobalLock(IntPtr memory);
[DllImport("kernel32.dll")] public static extern bool GlobalUnlock(IntPtr memory);
public struct Rect { public int Left, Top, Right, Bottom; }
'@
[Drover.Native]::SetProcessDPIAware() | Out-Null
$automation = [Windows.Automation.AutomationElement]
$everything = [Windows.Automation.Condition]::TrueCondition
New-Item $Pictures -ItemType Directory -Force | Out-Null
$Pictures = (Resolve-Path $Pictures).Path

function Get-Windows {
    $match = [Windows.Automation.PropertyCondition]::new($automation::ProcessIdProperty, $app.Id)
    $automation::RootElement.FindAll('Children', $match)
}

function Get-Window {
    $app.Refresh()
    if ($app.MainWindowHandle -ne [IntPtr]::Zero) { $automation::FromHandle($app.MainWindowHandle) }
}

# A dialog is a window of its own, so this looks through all of them.
function Get-Elements { Get-Windows | ForEach-Object { $_.FindAll('Descendants', $everything) } }

function Wait-For([string]$What, [scriptblock]$Test, [int]$Seconds = 20) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    $lastError = $null
    do {
        if ($app.HasExited) { throw "DroverHand exited with $('0x{0:X8}' -f $app.ExitCode) while waiting for $What." }
        $found = try { $lastError = $null; & $Test } catch [Windows.Automation.ElementNotAvailableException], [Runtime.InteropServices.COMException] { $lastError = $_.Exception.Message; $null }
        if ($found) { return $found }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $deadline)
    try { Save-Picture "failed" } catch [Windows.Automation.ElementNotAvailableException], [Runtime.InteropServices.COMException] {}
    try {
        Get-Elements | ForEach-Object { "$($_.Current.ControlType.ProgrammaticName): $($_.Current.Name)" } | Where-Object { $_ -notmatch ': $' } |
            Select-Object -First 80 | Out-Host
    } catch [Windows.Automation.ElementNotAvailableException], [Runtime.InteropServices.COMException] {}
    $detail = if ($lastError) { " ($lastError)" } else { '' }
    throw "Timed out waiting for $What.$detail"
}

function Find([string]$Name, [string]$Type = '') {
    Wait-For "'$Name'" {
        Get-Elements | Where-Object { $_.Current.Name -like $Name -and (!$Type -or $_.Current.ControlType.ProgrammaticName -eq "ControlType.$Type") } | Select-Object -First 1
    }
}

function Press([string]$Name, [string]$Type = '') {
    $element = Find $Name $Type
    $pattern = $null
    if ($element.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) { $pattern.Invoke() }
    elseif ($element.TryGetCurrentPattern([Windows.Automation.TogglePattern]::Pattern, [ref]$pattern)) { $pattern.Toggle() }
    else { throw "'$Name' cannot be pressed by assistive software." }
}

function Open-More {
    Wait-For 'More to open' {
        $all = @(Get-Elements)
        if ($all | Where-Object { $_.Current.Name -eq 'Projects' -and $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Button' }) {
            return $true
        }
        $more = $all | Where-Object { $_.Current.Name -eq 'More' -and $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Button' } | Select-Object -First 1
        if (!$more) { return $null }
        $pattern = $null
        if ($more.TryGetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$pattern)) {
            if ($pattern.Current.ExpandCollapseState -eq [Windows.Automation.ExpandCollapseState]::Collapsed) {
                $pattern.Expand()
            }
        }
        $null
    } | Out-Null
}

function Enter([string]$Name, [string]$Text) {
    $element = Find $Name 'Edit'
    $element.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).SetValue($Text)
}

function Wait-Server([string]$Line, [int]$Seconds = 20) {
    Wait-For "the server to log '$Line'" { Select-String -Path $serverLog -Pattern $Line -Quiet } $Seconds | Out-Null
}

function Save-Picture([string]$Name) {
    $window = Get-Window
    if (!$window) { return }
    $handle = [IntPtr]$window.Current.NativeWindowHandle
    $bounds = [Drover.Native+Rect]::new()
    [Drover.Native]::GetWindowRect($handle, [ref]$bounds) | Out-Null
    $bitmap = [Drawing.Bitmap]::new($bounds.Right - $bounds.Left, $bounds.Bottom - $bounds.Top)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $target = $graphics.GetHdc()
    # Flag 2 includes content that the graphics card composes.
    [Drover.Native]::PrintWindow($handle, $target, 2) | Out-Null
    $graphics.ReleaseHdc($target)
    $bitmap.Save((Join-Path $Pictures "$Mode-$Name.png"))
    $graphics.Dispose()
    $bitmap.Dispose()
}

# How light a saved picture is, from 0 to 1: its title bar, and all of it.
function Measure-Light([string]$Name) {
    $bitmap = [Drawing.Bitmap]::new((Join-Path $Pictures "$Mode-$Name.png"))
    $all = foreach ($x in 1..19) { foreach ($y in 1..19) { $bitmap.GetPixel($bitmap.Width * $x / 20, $bitmap.Height * $y / 20).GetBrightness() } }
    $bitmap.GetPixel($bitmap.Width / 2, 16).GetBrightness()
    ($all | Measure-Object -Average).Average
    $bitmap.Dispose()
}

# Each value that the app keeps encrypted, as it is in its file and as this Windows account can read it.
function Read-Secrets {
    Get-ChildItem "$env:LOCALAPPDATA\DroverHand\App\Secrets" -Filter *.bin -ErrorAction SilentlyContinue | ForEach-Object {
        $sealed = [IO.File]::ReadAllBytes($_.FullName)
        $plain = [Security.Cryptography.ProtectedData]::Unprotect($sealed, $null, 'CurrentUser')
        [pscustomobject]@{ Name = $_.Name; Sealed = [Text.Encoding]::Latin1.GetString($sealed); Plain = [Text.Encoding]::UTF8.GetString($plain) }
    }
}

# A dialog and the window behind it, as a person sees them.
function Save-Screen([string]$Name) {
    Start-Sleep -Seconds 1
    $area = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bitmap = [Drawing.Bitmap]::new($area.Width, $area.Height)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $graphics.CopyFromScreen($area.Location, [Drawing.Point]::Empty, $area.Size)
    $bitmap.Save((Join-Path $Pictures "$Mode-$Name.png"))
    $graphics.Dispose()
    $bitmap.Dispose()
}

# The pixels of the taskbar without its clock and the icons beside it, below a window that reaches over its edge.
function Read-Taskbar {
    $screen = [Windows.Forms.Screen]::PrimaryScreen
    $area = [Drawing.Rectangle]::FromLTRB(0, $screen.WorkingArea.Bottom + 14, $screen.Bounds.Right - 240, $screen.Bounds.Bottom)
    $bitmap = [Drawing.Bitmap]::new($area.Width, $area.Height)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $graphics.CopyFromScreen($area.Location, [Drawing.Point]::Empty, $area.Size)
    $data = $bitmap.LockBits([Drawing.Rectangle]::new([Drawing.Point]::Empty, $area.Size), 'ReadOnly', 'Format32bppRgb')
    $pixels = [int[]]::new($area.Width * $area.Height)
    [Runtime.InteropServices.Marshal]::Copy($data.Scan0, $pixels, 0, $pixels.Length)
    $bitmap.UnlockBits($data)
    $graphics.Dispose()
    $bitmap.Dispose()
    , $pixels
}

function Measure-Change([int[]]$Before, [int[]]$After) {
    $changed = 0
    for ($at = 0; $at -lt $Before.Length; $at++) { if ($Before[$at] -ne $After[$at]) { $changed++ } }
    $changed
}

# How many colors a control shows inside its focus ring. One means that a person sees nothing there.
function Measure-Colors($Element) {
    $area = $Element.Current.BoundingRectangle
    $bitmap = [Drawing.Bitmap]::new([int]$area.Width - 12, [int]$area.Height - 12)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $graphics.CopyFromScreen([int]$area.X + 6, [int]$area.Y + 6, 0, 0, $bitmap.Size)
    $colors = foreach ($x in 0..($bitmap.Width - 1)) { foreach ($y in 0..($bitmap.Height - 1)) { $bitmap.GetPixel($x, $y).ToArgb() } }
    $graphics.Dispose()
    $bitmap.Dispose()
    @($colors | Sort-Object -Unique).Count
}

function Set-Width([int]$Width, [int]$Height = 740) {
    [Drover.Native]::MoveWindow([IntPtr](Get-Window).Current.NativeWindowHandle, 0, 0, $Width, $Height, $true) | Out-Null
    Start-Sleep -Seconds 1
}

# A real pointer and a real keyboard, for what assistive software does not do.
function Move-Mouse([double]$X, [double]$Y) {
    $screen = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    # The app hears only moves that change the place, and the first one into a window only says that the
    # mouse came in. Moves by a distance are scaled by Windows, so a short one can change nothing.
    foreach ($left in 9, 6, 3, 0) {
        $across = [Math]::Ceiling(([int]$X - $left) * 65536 / $screen.Width)
        $down = [Math]::Ceiling([int]$Y * 65536 / $screen.Height)
        [Drover.Native]::mouse_event(0x8001, $across, $down, 0, [UIntPtr]::Zero)
        Start-Sleep -Milliseconds 40
    }
}

function Push-Mouse([ValidateSet('left', 'right')][string]$Button = 'left') {
    $down, $up = if ($Button -eq 'left') { 2, 4 } else { 8, 16 }
    [Drover.Native]::mouse_event($down, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 60
    [Drover.Native]::mouse_event($up, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 250
}

function Click($Element, [string]$Button = 'left') {
    $area = $Element.Current.BoundingRectangle
    Move-Mouse ($area.X + $area.Width / 2) ($area.Y + $area.Height / 2)
    Push-Mouse $Button
}

function Turn-Wheel([int]$Notches) {
    [Drover.Native]::mouse_event(0x800, 0, 0, 120 * $Notches, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 120
}

# Virtual keys, all but the last held down.
function Push-Keys([byte[]]$Keys) {
    foreach ($key in $Keys) { [Drover.Native]::keybd_event($key, 0, 0, [UIntPtr]::Zero) }
    [array]::Reverse($Keys)
    foreach ($key in $Keys) { [Drover.Native]::keybd_event($key, 0, 2, [UIntPtr]::Zero) }
    Start-Sleep -Milliseconds 250
}

function Wait-Gone([string]$Name) {
    Wait-For "'$Name' to go away" { !(Get-Elements | Where-Object { $_.Current.Name -like $Name }) } | Out-Null
}

function Start-Sample([string]$Name) {
    $env:SAMPLE_MODE = $Mode
    $script:serverLog = Join-Path $Pictures "server-$Name.log"
    $script:server = Start-Process node -ArgumentList (Join-Path $PSScriptRoot 'sample.mjs'), $Port -PassThru -NoNewWindow -RedirectStandardOutput $serverLog
    $env:DROVER_LOG = Join-Path $Pictures "app-$Name.log"
}

function Start-App([string[]]$Arguments) {
    $options = @{ FilePath = Join-Path $Stage 'DroverHand.exe'; PassThru = $true }
    if ($Arguments) { $options.ArgumentList = $Arguments }
    $script:app = Start-Process @options
}

function Close-Window([IntPtr]$Handle = (Get-Window).Current.NativeWindowHandle) {
    [Drover.Native]::PostMessageW($Handle, 0x10, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
}

function Stop-Everything {
    foreach ($process in $app, $server) { if ($process -and !$process.HasExited) { Stop-Process $process -Force } }
    Get-Content $serverLog | Out-Host
    if (Test-Path $env:DROVER_LOG) { Get-Content $env:DROVER_LOG -Tail 60 | Out-Host }
}
