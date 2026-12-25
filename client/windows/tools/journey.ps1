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
. (Join-Path $PSScriptRoot 'app.ps1')
Start-Sample $Mode
Start-App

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
    $bar, $all = Measure-Light '03-chats'
    if (($Mode -eq 'dark') -ne ($bar -lt 0.4) -or ($Mode -eq 'dark') -ne ($all -lt 0.4)) { throw "The $Mode window is $all light, and its title bar $bar." }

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
    Find 'Skill trail-check,*' 'Button' | Out-Null
    Save-Picture '05-skills'
    Press 'Skill trail-check,*' 'Button'
    Wait-For 'the skill in the message' {
        (Find 'Message*' 'Edit').GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value.Trim() -eq '@trail-check'
    } | Out-Null
    Press 'Send' 'Button'
    Wait-Server 'message names a skill'

    Open-More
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
    foreach ($dialog in ('Change password*', 'Keep password', 'password'), ('About', 'Close About', 'about')) {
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
    Close-Window
    if (!$app.WaitForExit(15000)) { throw 'The app did not close.' }
    if (Get-Process DroverHandDesktop -ErrorAction SilentlyContinue) { throw 'Desktop control outlived the app.' }

    # A second start keeps the sign-in.
    Start-App
    Find 'Chats' 'Button' | Out-Null
    Save-Picture '10-restored'
    # Signing out leaves nothing for the next journey.
    Press 'Settings' 'Button'
    Press 'Sign out' 'Button'
    Find 'Server address' | Out-Null
    Wait-For 'the sign-in to be forgotten' { !(Read-Secrets | Where-Object { $_.Plain -like 'drover.native.refresh:*' }) } | Out-Null
    Write-Output "The $Mode journey passed."
}
finally { Stop-Everything }
