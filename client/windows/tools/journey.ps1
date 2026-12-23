# Drives the staged app through its main screens against the sample server, the way Narrator
# and other assistive software would, and saves a picture of each one.
param(
    [Parameter(Mandatory)][string]$Stage,
    [Parameter(Mandatory)][string]$Pictures,
    [ValidateSet('light', 'dark')][string]$Mode = 'light',
    [int]$Port = 18080,
    # Also shares the real screen of this Windows session.
    [switch]$Screen,
    # An earlier journey left this computer paired, with a server that no longer knows it.
    [switch]$Paired
)
$ErrorActionPreference = 'Stop'
# The app keeps its sign-in and pairing in the Windows account, so this never runs on a person's own.
if (!$env:CI) { throw 'Run this in a disposable Windows account with CI=1.' }
Add-Type -AssemblyName System.Drawing, UIAutomationClient, UIAutomationTypes, System.Windows.Forms
Add-Type -Namespace Drover -Name Native -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr window, IntPtr target, uint flags);
[DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr window, out Rect bounds);
[DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr window, int x, int y, int width, int height, bool paint);
[DllImport("user32.dll")] public static extern bool PostMessageW(IntPtr window, uint message, IntPtr word, IntPtr data);
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
public struct Rect { public int Left, Top, Right, Bottom; }
'@
[Drover.Native]::SetProcessDPIAware() | Out-Null
$automation = [Windows.Automation.AutomationElement]
$everything = [Windows.Automation.Condition]::TrueCondition
New-Item $Pictures -ItemType Directory -Force | Out-Null
$Pictures = (Resolve-Path $Pictures).Path

$env:DROVER_LOG = Join-Path $Pictures "app-$Mode.log"
$env:SAMPLE_MODE = $Mode
$serverLog = Join-Path $Pictures "server-$Mode.log"
$server = Start-Process node -ArgumentList (Join-Path $PSScriptRoot 'sample.mjs'), $Port -PassThru -NoNewWindow -RedirectStandardOutput $serverLog
$app = Start-Process (Join-Path $Stage 'DroverHand.exe') -PassThru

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
    do {
        if ($app.HasExited) { throw "DroverHand exited with $('0x{0:X8}' -f $app.ExitCode) while waiting for $What." }
        $found = try { & $Test } catch [Windows.Automation.ElementNotAvailableException] { $null }
        if ($found) { return $found }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $deadline)
    Save-Picture "failed"
    Get-Elements | ForEach-Object { "$($_.Current.ControlType.ProgrammaticName): $($_.Current.Name)" } | Where-Object { $_ -notmatch ': $' } |
        Select-Object -First 80 | Out-Host
    throw "Timed out waiting for $What."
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

function Set-Width([int]$Width) {
    [Drover.Native]::MoveWindow([IntPtr](Get-Window).Current.NativeWindowHandle, 0, 0, $Width, 740, $true) | Out-Null
    Start-Sleep -Seconds 1
}

try {
    Enter 'Server address' "http://127.0.0.1:$Port"
    Save-Picture '01-connect'
    Press 'Connect' 'Button'
    Enter 'Email address' 'sample@example.test'
    Enter 'Password' 'sample-password'
    Save-Picture '02-sign-in'
    Press 'Sign in' 'Button'
    Wait-Server 'signed in'
    Wait-Server 'session'
    Find 'Chats' 'Button' | Out-Null
    Start-Sleep -Seconds 1
    Save-Picture '03-chats'

    Press '*Sample Planner*' 'Button'
    Find '*northern trail is closed*' | Out-Null
    Enter 'Message*' "A message from`nthe Windows app"
    Start-Sleep -Seconds 1
    Save-Picture '04-composer'
    # A mouse click moves focus out of the message first.
    (Find 'Message*' 'Edit').SetFocus()
    (Find 'Send' 'Button').SetFocus()
    Press 'Send' 'Button'
    Wait-Server 'message "A message from\\nthe Windows app"'
    Wait-Server 'reply streamed'
    Find '*over one open connection*' | Out-Null
    Wait-For 'the message field to empty' {
        !(Find 'Message*' 'Edit').GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value.Trim()
    } | Out-Null
    Save-Picture '05-reply'

    # Typing @ offers the bot's skills, and pressing one puts its name in the message.
    Enter 'Message*' '@'
    Find '@trail-check*' | Out-Null
    Save-Picture '05-skills'
    Press '@trail-check*'
    Wait-For 'the skill in the message' {
        (Find 'Message*' 'Edit').GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value.Trim() -eq '@trail-check'
    } | Out-Null
    Press 'Send' 'Button'
    Wait-Server 'message names a skill'

    foreach ($tab in 'Projects', 'Crew', 'Connections', 'Settings', 'Computers') {
        Press $tab 'Button'
        Start-Sleep -Seconds 2
        Save-Picture "06-$($tab.ToLower())"
    }

    Set-Width 420
    Find 'Reload your computers' 'Button' | Out-Null
    Save-Picture '06-narrow'
    Set-Width 1180
    Press 'Settings' 'Button'
    foreach ($dialog in ('Change password*', 'Keep password', 'password'), ('About*', 'Close About', 'about')) {
        $open, $close, $name = $dialog
        Press $open 'Button'
        Find $close 'Button' | Out-Null
        Save-Screen "06-dialog-$name"
        Press $close 'Button'
        Wait-For "the $name dialog to close" { !(Get-Elements | Where-Object { $_.Current.Name -eq $close }) } | Out-Null
    }
    Press 'Computers' 'Button'

    if ($Paired) {
        Press 'Remove pairing' 'Button'
        Find 'Remove this pairing?*' | Out-Null
        Press 'Remove pairing' 'Button'
    }
    Press 'Pair this computer' 'Button'
    Wait-Server 'paired windows'
    Find 'Start sharing' 'Button' | Out-Null
    Save-Picture '07-paired'
    if ($Screen) {
        Press 'Screen' 'Button'
        Press 'Start sharing' 'Button'
        # The first session downloads the pinned driver.
        Wait-Server 'shared screen \d+x\d+' 120
        Find 'Stop sharing' 'Button' | Out-Null
        Save-Picture '08-sharing'
        Press 'Pause screen' 'Button'
        Find 'Resume screen' 'Button' | Out-Null
        Set-Width 420
        Save-Picture '09-narrow-sharing'
        Set-Width 1180
        Press 'Stop sharing' 'Button'
        Find 'Stopped. No access is active.' | Out-Null
    }

    # Closing the window ends the app and the desktop control program with it.
    [Drover.Native]::PostMessageW([IntPtr](Get-Window).Current.NativeWindowHandle, 0x10, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
    if (!$app.WaitForExit(15000)) { throw 'The app did not close.' }
    if (Get-Process DroverHandDesktop -ErrorAction SilentlyContinue) { throw 'Desktop control outlived the app.' }

    # A second start keeps the sign-in.
    $app = Start-Process (Join-Path $Stage 'DroverHand.exe') -PassThru
    Find 'Chats' 'Button' | Out-Null
    Save-Picture '10-restored'
    # Signing out leaves nothing for the next journey.
    Press 'Settings' 'Button'
    Press 'Sign out' 'Button'
    Find 'Server address' | Out-Null
    Write-Output "The $Mode journey passed."
}
finally {
    foreach ($process in $app, $server) { if ($process -and !$process.HasExited) { Stop-Process $process -Force } }
    Get-Content $serverLog | Out-Host
    if (Test-Path $env:DROVER_LOG) { Get-Content $env:DROVER_LOG -Tail 60 | Out-Host }
}
