# Checks what a picture cannot show: keys, the mouse, announcements, files, notifications, the
# window's place, a shared folder and a sandbox screen. Each part reports on its own, so one run
# names everything that is wrong.
param(
    [Parameter(Mandatory)][string]$Stage,
    [Parameter(Mandatory)][string]$Pictures,
    [int]$Port = 18081
)
$Mode = 'light'
. (Join-Path $PSScriptRoot 'app.ps1')
. (Join-Path $PSScriptRoot 'narrator.ps1')
$settings = 'HKCU:\Software\Forrest Technologies\DroverHand'
$startup = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$problems = [Collections.Generic.List[string]]::new()

function Read-Value([string]$Path, [string]$Name) { (Get-ItemProperty $Path -Name $Name -ErrorAction SilentlyContinue).$Name }

function Check([string]$Name, [scriptblock]$Steps) {
    try {
        if ($app.HasExited) { Start-App }
        & $Steps
        Write-Output "passed: $Name"
    } catch {
        Write-Output "FAILED: $Name. $_ $($_.InvocationInfo.PositionMessage)"
        $problems.Add("$Name. $_")
        Save-Screen "failed-$($problems.Count)"
        # The next part starts from the first screen.
        if (!$app.HasExited) { Stop-Process $app -Force; $app.WaitForExit() }
        Start-App
        Find 'Chats' 'Button' | Out-Null
    }
}

function Open-Chat {
    Press 'Chats' 'Button'
    Press '*Sample Planner*' 'Button'
    Find 'Message*' 'Edit' | Out-Null
    Find '*northern trail is closed*' | Out-Null
}

function Wait-Focus([string]$Name) {
    Wait-For "'$Name' to have the focus" { $automation::FocusedElement.Current.Name -like $Name } | Out-Null
}

# How far apart two parts of a drawing are.
function Measure-Distance($One, $Other) {
    $a, $b = $One.Current.BoundingRectangle, $Other.Current.BoundingRectangle
    [Math]::Sqrt([Math]::Pow($a.X - $b.X, 2) + [Math]::Pow($a.Y - $b.Y, 2))
}

# A Windows file dialog: the field takes a path, and button 1 accepts it. PowerShell cannot use the
# controls of Windows' own dialogs through automation, so the path is pasted. A save dialog ignores
# text that arrives in another way.
function Answer-Dialog([string]$Field, [string]$Path) {
    $edit = Wait-For 'the file dialog' {
        Get-Elements | Where-Object { $_.Current.AutomationId -eq $Field -and $_.Current.ClassName -eq 'Edit' } | Select-Object -First 1
    }
    [Windows.Forms.Clipboard]::SetText($Path)
    Click $edit
    Push-Keys 0x11, 0x41
    Push-Keys 0x11, 0x56
    $accept = Wait-For 'its button' {
        Get-Elements | Where-Object { $_.Current.AutomationId -eq '1' -and $_.Current.ClassName -eq 'Button' } | Select-Object -First 1
    }
    [Drover.Native]::PostMessageW([IntPtr]$accept.Current.NativeWindowHandle, 0xF5, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
}

. (Join-Path $PSScriptRoot 'clear-desktop.ps1')
if ($env:GITHUB_ACTIONS -eq 'true' -and $env:RUNNER_ENVIRONMENT -eq 'github-hosted') {
    # GitHub's computers run in UTC, which is also what an app shows when it can't find the time zone.
    Set-TimeZone 'Pacific Standard Time'
}
$automation::RootElement.FindAll('Children', $everything) | ForEach-Object {
    "window: $((Get-Process -Id $_.Current.ProcessId -ErrorAction SilentlyContinue).Name) $($_.Current.ClassName) '$($_.Current.Name)'"
}
Save-Screen 'desktop'

try {
    # A runner has Windows animations off, which is also how a person asks for less motion.
    [Drover.Native]::SystemParametersInfoW(0x1043, 0, [IntPtr]1, 3) | Out-Null
    # Not every computer has the same apps. Bots can open the ones with a shortcut in the Start menu.
    $names = (Get-ChildItem "$env:ProgramData\Microsoft\Windows\Start Menu\Programs", "$env:APPDATA\Microsoft\Windows\Start Menu\Programs" -Filter *.lnk -Recurse).BaseName
    $env:SAMPLE_APP = 'Notepad', 'Character Map', 'Paint', 'WordPad', 'Microsoft Edge' | Where-Object { $_ -in $names } | Select-Object -First 1
    Write-Output "app to allow: $env:SAMPLE_APP"
    Start-Sample 'features'
    Start-App
    Enter 'Server address' "http://127.0.0.1:$Port"
    Press 'Connect' 'Button'
    Enter 'Email address' 'sample@example.test'
    Enter 'Password' 'sample-password'
    Press 'Sign in' 'Button'
    Find 'Chats' 'Button' | Out-Null
    # Announcements are heard only from a window that already exists.
    Start-Listening

    if ((Get-TimeZone).Id -eq 'Pacific Standard Time') {
        Check 'times and schedules follow the time zone of Windows' {
            Open-Chat
            # The sample message was sent at noon in UTC.
            Find '4:00?AM' | Out-Null
            Press 'Settings' 'Button'
            Press 'Usage*' 'Button'
            Find 'Period in America/Los_Angeles' | Out-Null
            Press 'Back to settings' 'Button'
            Wait-Gone 'Period in *'
        }
    }

    Check 'zoom keys change the size and say it' {
        Open-Chat
        Click (Find 'Message*' 'Edit')
        Push-Keys 0x11, 0xBB
        Wait-Announced 'Zoom 110 percent'
        if ((Read-Value $settings 'WorkspaceZoom') -ne 1) { throw 'The zoom was not kept.' }
        Push-Keys 0x11, 0x30
        Wait-Announced 'Zoom 100 percent'
    }

    Check 'Escape closes the search' {
        Open-Chat
        Click (Find 'Search messages' 'Button')
        Find 'Close search' 'Button' | Out-Null
        Push-Keys 0x1B
        Wait-Gone 'Close search'
    }

    Check 'the find keys work anywhere in the window' {
        Open-Chat
        Click (Find 'Message*' 'Edit')
        Push-Keys 0x11, 0x46
        Wait-Focus 'Find in conversation*'
        Enter 'Find in conversation*' 'trail'
        function Read-Match { (Get-Elements | Where-Object { $_.Current.Name -match '^\d+ of \d+$' } | Select-Object -First 1).Current.Name }
        $first = Wait-For 'the matches' { Read-Match }
        $total = [int]($first -split ' ')[-1]
        if ($total -lt 2) { throw "There are only $total matches." }
        function Step-Match([byte[]]$Keys, [string]$Wanted) {
            $before = Read-Match
            Push-Keys $Keys
            Wait-For "another match than $before" { $now = Read-Match; $now -and $now -ne $before -and (!$Wanted -or $now -eq $Wanted) } | Out-Null
        }
        # In the field: Enter, and Shift with it for the one before.
        Step-Match 0x0D
        Step-Match (0x10, 0x0D) $first
        Save-Picture 'find'
        # In the message field: F3, and Shift with it.
        Click (Find 'Message*' 'Edit')
        Step-Match 0x72
        Step-Match (0x10, 0x72) $first
        Push-Keys 0x1B
        Wait-Gone 'Close find'
        # From the field, closing gives the focus back to where the person was.
        Push-Keys 0x11, 0x46
        Wait-Focus 'Find in conversation*'
        Push-Keys 0x1B
        Wait-Gone 'Close find'
        Wait-Focus 'Message*'
        # Each of two open searches hears its own Escape, also from another field than the message field.
        Push-Keys 0x11, 0x10, 0x46
        Wait-Focus 'Search messages'
        Push-Keys 0x11, 0x46
        Wait-Focus 'Find in conversation*'
        Push-Keys 0x1B
        Wait-Gone 'Close find'
        Wait-Focus 'Search messages'
        Push-Keys 0x11, 0x46
        Wait-Focus 'Find in conversation*'
        Click (Find 'Search messages' 'Edit')
        Wait-Focus 'Search messages'
        Push-Keys 0x1B
        Wait-Gone 'Close search'
        Press 'Close find' 'Button'
        Wait-Gone 'Close find'
    }

    Check 'arrow keys move through what the search found' {
        Open-Chat
        Click (Find 'Message*' 'Edit')
        Push-Keys 0x11, 0x10, 0x46
        Wait-Focus 'Search messages'
        Enter 'Search messages' 'trail'
        Wait-Server 'searched "trail"'
        Find '*: Can you check the trail*' 'Button' | Out-Null
        Push-Keys 0x28
        Wait-Focus '*: Can you check the trail*'
        Push-Keys 0x28
        Wait-Focus '*northern trail is closed*'
        Push-Keys 0x26
        Wait-Focus '*: Can you check the trail*'
        # A letter goes on with the words.
        Push-Keys 0x53
        Wait-Focus 'Search messages'
        Push-Keys 0x58
        Wait-For 'both letters at the end' {
            (Find 'Search messages' 'Edit').GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value.Trim() -eq 'trailsx'
        } | Out-Null
        Find '*: Can you check the trail*' 'Button' | Out-Null
        Push-Keys 0x28
        Wait-Focus '*: Can you check the trail*'
        Push-Keys 0x1B
        Wait-Gone 'Close search'
    }

    Check 'knowledge pages work with the keyboard, the wheel and a folder' {
        Set-Width 1024
        # The pages and the open page stand side by side.
        Press 'Collapse sidebar' 'Button'
        try {
            Find 'Show sidebar' 'Button' | Out-Null
            Press 'More' 'Button'
            Press 'Knowledge' 'Button'
            Find 'Edit page' 'Button' | Out-Null
            (Find 'trails, 3 pages' 'Button').SetFocus()
            Push-Keys 0x27
            Find 'Old bridge, not checked' 'Button' | Out-Null
            Push-Keys 0x28
            Wait-Focus 'Northern trail'
            Push-Keys 0x25
            Wait-Focus 'trails, 3 pages'
            Push-Keys 0x25
            Wait-Gone 'Old bridge, not checked'
            Push-Keys 0x26
            Wait-Focus 'Sample guide'
            Save-Picture 'knowledge'

            Press 'Edit page' 'Button'
            Enter 'Title' 'Sample guide again'
            Click (Find 'Title' 'Edit')
            Push-Keys 0x11, 0x0D
            Wait-Server 'page saved "Sample guide again"'
            Find 'Page saved.' | Out-Null
            Press 'Edit page' 'Button'
            Enter 'Title' 'Not kept'
            Click (Find 'Title' 'Edit')
            Push-Keys 0x1B
            Find 'Leave without saving?' | Out-Null
            Push-Keys 0x1B
            Wait-Gone 'Leave without saving?'
            Find 'Save page' 'Button' | Out-Null
            Start-Sleep -Seconds 1
            # The person stays, and the field still takes letters and the keys of the editor.
            Push-Keys 0x58
            Wait-For 'the letter in the title' {
                (Find 'Title' 'Edit').GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value -match 'x'
            } | Out-Null
            Push-Keys 0x11, 0x0D
            Wait-Server 'page saved ".*x.*"'
            Find 'Page saved.' | Out-Null
            Press 'Edit page' 'Button'
            Enter 'Title' 'Not kept'
            Click (Find 'Title' 'Edit')
            Push-Keys 0x1B
            Press 'Discard changes' 'Button'
            Wait-Gone 'Save page'

            # Without room beside the name it is in the menu.
            if (!(Get-Elements | Where-Object { $_.Current.Name -eq 'Show links' })) { Press 'Knowledge base actions' 'Button' }
            Press 'Show links' 'Button'
            $north, $south = (Find 'Northern trail, links to 1 page*' 'Button'), (Find 'Southern loop, links to 0 pages*' 'Button')
            Start-Sleep -Seconds 1
            $apart = Measure-Distance $north $south
            $a = $north.Current.BoundingRectangle
            Move-Mouse (($a.X + $a.Right) / 2) (($a.Y + $a.Bottom) / 2)
            Turn-Wheel 1
            Wait-For 'the drawing to grow' { (Measure-Distance $north $south) -gt $apart * 1.2 } | Out-Null
            $moved = [Math]::Max([Math]::Abs($north.Current.BoundingRectangle.X - $a.X), [Math]::Abs($north.Current.BoundingRectangle.Y - $a.Y))
            if ($moved -gt 12) { throw "The page under the mouse moved by $moved." }
            Save-Screen 'knowledge-links'
            Turn-Wheel -1
            Wait-For 'the drawing to shrink' { (Measure-Distance $north $south) -lt $apart * 1.1 } | Out-Null
            # Each page is where it is drawn.
            Click $north
            Find 'Open page' 'Button' | Out-Null
            Find 'Linked from 1 page' | Out-Null
            $north.SetFocus()
            Push-Keys 0x1B
            Wait-Gone 'Zoom in'

            $folder = New-Item (Join-Path $env:TEMP 'drover-pages\sub') -ItemType Directory -Force
            [IO.File]::WriteAllText("$($folder.Parent.FullName)\first.md", 'First')
            [IO.File]::WriteAllText("$($folder.Parent.FullName)\picture.png", 'not a page')
            [IO.File]::WriteAllText("$folder\second.md", 'Second')
            # Longer than Windows takes without a prefix.
            $deep = "\\?\$folder\$('a' * 120)\$('b' * 120)"
            [IO.Directory]::CreateDirectory($deep) | Out-Null
            [IO.File]::WriteAllText("$deep\deep.md", 'Deep')
            $closed = New-Item (Join-Path $folder.Parent.FullName 'closed') -ItemType Directory -Force
            icacls $closed.FullName /deny '*S-1-1-0:(RX)' | Out-Null
            Press 'Knowledge base actions' 'Button'
            Press 'Import pages' 'Button'
            Press 'Choose folder' 'Button'
            Answer-Dialog '1152' $folder.Parent.FullName
            Wait-Server 'reviewed .*first\.md=First .*deep\.md=Deep .*sub/second\.md=Second'
            Find '1 folder could not be opened*' | Out-Null
            Save-Screen 'knowledge-import'
            Press 'Import 3 pages' 'Button'
            Wait-Server 'imported 3 pages'
            Find 'Imported 3 pages*' | Out-Null
        } finally {
            # A failure here must not hide the one before it.
            try {
                Press 'Show sidebar' 'Button'
                # Its buttons are other ones than those of the closed sidebar.
                Find 'Collapse sidebar' 'Button' | Out-Null
            } catch { "The sidebar stayed closed: $_" }
        }
    }

    Check 'the offered skill is announced' {
        Open-Chat
        Click (Find 'Message*' 'Edit')
        Enter 'Message*' '@'
        Wait-Announced 'Bot Sample Scout, scout, 1 of 3'
        Enter 'Message*' '@tr'
        Wait-Announced 'Skill trail-check, Read the latest trail reports, 1 of 1'
        Enter 'Message*' ''
    }

    Check 'the right mouse button opens the message menu' {
        Open-Chat
        # Text a person can select has the menu of Windows, with Copy and Select All.
        # The time depends on the computer's time zone.
        Click (Find '[0-9]*:00?[AP]M') 'right'
        Find 'Close message' 'Button' | Out-Null
        Save-Screen 'message-menu'
        Push-Keys 0x1B
        Wait-Gone 'Close message'
    }

    Check 'a dialog takes the focus and Escape closes it' {
        Press 'Settings' 'Button'
        Press 'Change password*' 'Button'
        $field = Find 'Current password' 'Edit'
        Wait-For 'the first field to take the focus' { $field.Current.HasKeyboardFocus } | Out-Null
        Save-Screen 'dialog-focus'
        Push-Keys 0x1B
        Wait-Gone 'Keep password'
        # The keyboard is back in the window, on the control that had it.
        (Find 'Change password*' 'Button').SetFocus()
        foreach ($time in 1, 2) {
            Push-Keys 0x0D
            Find 'Keep password' 'Button' | Out-Null
            Start-Sleep -Seconds 1
            Push-Keys 0x1B
            Wait-Gone 'Keep password'
        }
        Press 'About' 'Button'
        Find 'Read third-party notices*' | Out-Null
        Start-Sleep -Seconds 1
        Push-Keys 0x1B
        Wait-Gone 'Read third-party notices*'
        # Each step replaces the control that had the focus.
        Press 'Runs' 'Button'
        Press 'Waiting for me' 'Button'
        Press '*Sample Planner*computer.handover*' 'Button'
        Find 'Back to waiting' 'Button' | Out-Null
        Start-Sleep -Seconds 1
        Push-Keys 0x09
        Wait-For 'Tab to find a control' { (Find 'Back to waiting' 'Button').Current.HasKeyboardFocus } | Out-Null
        Push-Keys 0x1B
        Wait-Gone 'Back to waiting'
        Find 'Close runs' 'Button' | Out-Null
        Start-Sleep -Seconds 1
        Push-Keys 0x1B
        Wait-Gone 'Close runs'
    }

    Check 'message actions show for the mouse and the keyboard' {
        Open-Chat
        $more = Find 'Message actions, reply*' 'Button'
        $window = (Get-Window).Current.BoundingRectangle
        Wait-For 'the actions to hide' {
            Move-Mouse ($window.X + $window.Width / 2) ($window.Y + 10)
            (Measure-Colors $more) -eq 1
        } | Out-Null
        $area = $more.Current.BoundingRectangle
        Wait-For 'the actions to show under the mouse' {
            Move-Mouse ($area.X + $area.Width / 2) ($area.Y + $area.Height / 2)
            (Measure-Colors $more) -gt 8
        } | Out-Null
        Save-Picture 'message-actions'
        Wait-For 'the actions to hide again' {
            Move-Mouse ($window.X + $window.Width / 2) ($window.Y + 10)
            (Measure-Colors $more) -eq 1
        } | Out-Null
        $more.SetFocus()
        Wait-For 'the actions to show for the keyboard' { (Measure-Colors $more) -gt 8 } | Out-Null
        # Showing them once took the focus away.
        Start-Sleep -Seconds 1
        if (!$more.Current.HasKeyboardFocus) { throw 'The message actions lost the focus.' }
        Push-Keys 0x0D
        Find 'Close message' 'Button' | Out-Null
        Push-Keys 0x1B
        Wait-Gone 'Close message'
    }

    Check 'reading back holds its place while a reply arrives' {
        Open-Chat
        Enter 'Message*' 'long'
        Click (Find 'Send' 'Button')
        Find '*Line 25 of a long*' | Out-Null
        $area = (Get-Window).Current.BoundingRectangle
        Move-Mouse ($area.X + $area.Width * 0.6) ($area.Y + $area.Height * 0.45)
        1..4 | ForEach-Object { Turn-Wheel 1 }
        Find 'Jump to latest' 'Button' | Out-Null
        Start-Sleep -Seconds 2
        Find 'Jump to latest' 'Button' | Out-Null
        Wait-Server 'reply streamed'
        Save-Picture 'reading-back'
        Find 'Jump to latest' 'Button' | Out-Null
        1..80 | ForEach-Object { Turn-Wheel -3 }
        Wait-Gone 'Jump to latest'
    }

    Check 'a question keeps the work for Enter and Esc' {
        Press 'Settings' 'Button'
        Press 'My reply style*' 'Button'
        Press 'Brief*' 'Button'
        foreach ($key in 0x0D, 0x1B) {
            Click (Find 'Close' 'Button')
            Find 'Discard' | Out-Null
            if ($key -eq 0x0D) { Save-Screen 'question' }
            Push-Keys $key
            Wait-Gone 'Discard'
            Find 'Use space defaults' 'Button' | Out-Null
        }
        # A hand moves a little during a click, which once ended every click in a dialog.
        $area = (Find 'Close' 'Button').Current.BoundingRectangle
        Move-Mouse ($area.X + $area.Width / 2) ($area.Y + $area.Height / 2)
        [Drover.Native]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
        # The button is measured first.
        Start-Sleep -Milliseconds 100
        Move-Mouse ($area.X + $area.Width / 2 + 3) ($area.Y + $area.Height / 2)
        [Drover.Native]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
        Click (Find 'Discard')
        Wait-Gone 'Use space defaults'
    }

    Check 'a click on a scroll bar scrolls and presses nothing' {
        # The arrow at the lower end of a bar covers a row. Another chat or place would open if the row heard it.
        function Push-Arrow([string]$Row, [double]$Y, [string]$Picture) {
            $element = Find $Row 'Button'
            $before = $element.Current.BoundingRectangle
            Move-Mouse ($before.Right - 3) $Y
            Save-Screen $Picture
            Push-Mouse
            Wait-For "the list to scroll in $Picture" { $element.Current.BoundingRectangle.Y -lt $before.Y } | Out-Null
            Start-Sleep -Seconds 1
            Find 'Message Sample Planner' 'Edit' | Out-Null
        }
        # With More closed, all chats fit at this height.
        Open-Chat
        Open-More
        Click (Find 'More' 'Button')
        Wait-Gone 'Projects'
        # Without a bar, the whole row works.
        $row = (Find 'Sample Scout, *' 'Button').Current.BoundingRectangle
        Move-Mouse ($row.Right - 3) ($row.Y + 20)
        Push-Mouse
        Find 'Message Sample Scout' 'Edit' | Out-Null
        Open-Chat
        # The same list scrolls only in a low window, so its bar has to come back.
        Set-Width 1024 400
        try {
            Push-Arrow 'Sample Planner, *' ((Find 'More' 'Button').Current.BoundingRectangle.Y - 10) 'scroll-bar'
            # The chat list is hidden and shown again here, and its bar has to work after that.
            Set-Width 1024 330
            Press 'Collapse sidebar' 'Button'
            Start-Sleep -Seconds 1
            Save-Screen 'scroll-bar-collapsed'
            Press 'Show sidebar' 'Button'
            Start-Sleep -Seconds 1
            $more = (Find 'More' 'Button').Current.BoundingRectangle
            Move-Mouse ($more.X + $more.Width / 2) ($more.Y - 30)
            Turn-Wheel 5
            Start-Sleep -Seconds 1
            Push-Arrow 'Sample Planner, *' ($more.Y - 10) 'scroll-bar-again'
            # The places under More have a list of their own.
            Open-More
            Start-Sleep -Seconds 1
            Push-Arrow 'Projects' ((Find 'Settings' 'Button').Current.BoundingRectangle.Y - 14) 'scroll-bar-more'
        } finally { Set-Width 1024 }
    }

    Check 'Enter sends and Shift+Enter starts a new line' {
        Open-Chat
        Click (Find 'Message*' 'Edit')
        Push-Keys 0x41
        Push-Keys 0x10, 0x0D
        Push-Keys 0x42
        Push-Keys 0x0D
        Wait-Server 'message "a\\nb"'
        # It shows again once the reply has ended.
        Find 'Attach file' 'Button' | Out-Null
        Wait-For 'the message field to empty' {
            !(Find 'Message*' 'Edit').GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value.Trim()
        } | Out-Null
    }

    Check 'Ctrl+Enter starts a new line when Enter alone sends' {
        Press 'Settings' 'Button'
        Press 'Chat on this device*' 'Button'
        Press 'Enter, and Ctrl or Cmd + Enter for a new line' 'Button'
        Find 'Shift + Enter also starts a new line.' | Out-Null
        Press 'Close chat preferences' 'Button'
        Open-Chat
        Click (Find 'Message*' 'Edit')
        Push-Keys 0x43
        Push-Keys 0x11, 0x0D
        Push-Keys 0x44
        Push-Keys 0x0D
        Wait-Server 'message "c\\nd"'
        # It shows again once the reply has ended.
        Find 'Attach file' 'Button' | Out-Null
    }

    Check 'files are chosen, saved, pasted and dropped' {
        $folder = New-Item (Join-Path $env:TEMP 'drover-files') -ItemType Directory -Force
        foreach ($name in 'chosen', 'pasted', 'dropped') { [IO.File]::WriteAllText("$folder\$name.txt", "$name words") }
        Open-Chat
        Press 'Attach file' 'Button'
        Answer-Dialog '1148' "$folder\chosen.txt"
        Wait-Server 'uploaded "chosen.txt" "chosen words"'
        Press 'Preview chosen.txt' 'Button'
        Press 'Save file' 'Button'
        Answer-Dialog '1001' "$folder\saved.txt"
        Wait-For 'the saved file' { Test-Path "$folder\saved.txt" } | Out-Null
        if ([IO.File]::ReadAllText("$folder\saved.txt") -ne 'chosen words') { throw 'The saved file differs.' }
        Press 'Close file' 'Button'
        Press 'Remove chosen.txt' 'Button'
        Wait-Gone 'Remove chosen.txt'

        $paste = [Collections.Specialized.StringCollection]::new()
        $paste.Add("$folder\pasted.txt") | Out-Null
        [Windows.Forms.Clipboard]::SetFileDropList($paste)
        Click (Find 'Message*' 'Edit')
        Push-Keys 0x11, 0x56
        Wait-Server 'uploaded "pasted.txt" "pasted words"'
        Press 'Remove pasted.txt' 'Button'
        Wait-Gone 'Remove pasted.txt'

        # What Explorer sends to a window that accepts files.
        $bytes = [byte[]](20, 0, 0, 0) + [byte[]]::new(12) + [byte[]](1, 0, 0, 0) + [Text.Encoding]::Unicode.GetBytes("$folder\dropped.txt`0`0")
        $memory = [Drover.Native]::GlobalAlloc(0x42, [UIntPtr]::new($bytes.Length))
        $target = [Drover.Native]::GlobalLock($memory)
        [Runtime.InteropServices.Marshal]::Copy($bytes, 0, $target, $bytes.Length)
        [Drover.Native]::GlobalUnlock($memory) | Out-Null
        [Drover.Native]::PostMessageW([IntPtr](Get-Window).Current.NativeWindowHandle, 0x233, $memory, [IntPtr]::Zero) | Out-Null
        Wait-Server 'uploaded "dropped.txt" "dropped words"'
        Press 'Remove dropped.txt' 'Button'
    }

    Check 'a file sent from Explorer goes into a draft' {
        $sent = Join-Path (New-Item (Join-Path $env:TEMP 'drover-files') -ItemType Directory -Force).FullName 'sent.txt'
        [IO.File]::WriteAllText($sent, 'sent words')
        # The shortcut in Send to starts the app with the file, and the open app takes it.
        $again = Start-Process (Join-Path $Stage 'DroverHand.exe') "`"$sent`"" -PassThru
        if (!$again.WaitForExit(20000)) { throw 'A second app stayed open.' }
        Find 'sent.txt' | Out-Null
        Press 'Sample Planner, planner' 'Button'
        Save-Screen 'sent-file'
        Press 'Add to draft' 'Button'
        Wait-Server 'uploaded "sent.txt" "sent words"'
        Press 'Remove sent.txt' 'Button'
        Wait-Gone 'Remove sent.txt'
    }

    Check 'the sign-in is kept encrypted' {
        $kept = @(Read-Secrets)
        $signIn = @($kept | Where-Object { $_.Plain.StartsWith("drover.native.refresh:http://127.0.0.1:$Port/") })
        if ($signIn.Count -ne 1) { throw "The app keeps $($signIn.Count) sign-ins." }
        $token = $signIn[0].Plain.Split([char]0)[1]
        if ($token.Length -lt 20) { throw 'The sign-in is empty.' }
        foreach ($value in $kept) {
            if ($value.Sealed -match 'drover\.|127\.0\.0\.1') { throw "$($value.Name) can be read without Windows." }
        }
        # Nothing else that the app writes holds it either.
        foreach ($file in Get-ChildItem "$env:LOCALAPPDATA\DroverHand" -Recurse -File) {
            $stream = [IO.File]::Open($file.FullName, 'Open', 'Read', 'ReadWrite, Delete')
            $copy = [IO.MemoryStream]::new()
            $stream.CopyTo($copy)
            $stream.Dispose()
            $bytes = $copy.ToArray()
            if ([Text.Encoding]::Latin1.GetString($bytes).Contains($token) -or [Text.Encoding]::Unicode.GetString($bytes).Contains($token)) {
                throw "$($file.Name) holds the sign-in as it is."
            }
        }
    }

    Check 'About names the version and opens the notices' {
        Press 'Settings' 'Button'
        Press 'About' 'Button'
        Find (Get-Item (Join-Path $Stage 'DroverHand.exe')).VersionInfo.ProductVersion | Out-Null
        $first = Get-Content (Join-Path $Stage 'THIRD-PARTY-NOTICES.txt') | Where-Object { $_.Trim() } | Select-Object -First 1
        $shown = "*$([Management.Automation.WildcardPattern]::Escape($first.Trim()))*"
        Press 'Read third-party notices' 'Button'
        Find $shown | Out-Null
        Save-Screen 'notices'
        Push-Keys 0x1B
        Wait-Gone $shown
        if (Get-Elements | Where-Object { $_.Current.Name -eq 'Close About' }) { Press 'Close About' 'Button' }
        Wait-Gone 'Close About'
    }

    Check 'the window comes back where it was' {
        $handle = [IntPtr](Get-Window).Current.NativeWindowHandle
        [Drover.Native]::MoveWindow($handle, 40, 30, 900, 640, $true) | Out-Null
        Close-Window $handle
        if (!$app.WaitForExit(15000)) { throw 'The app did not close.' }
        Start-App
        Find 'Chats' 'Button' | Out-Null
        $place = [Drover.Native+Rect]::new()
        [Drover.Native]::GetWindowRect([IntPtr](Get-Window).Current.NativeWindowHandle, [ref]$place) | Out-Null
        $found = $place.Left, $place.Top, ($place.Right - $place.Left), ($place.Bottom - $place.Top) -join ' '
        if ($found -ne '40 30 900 640') { throw "The window opened at $found." }
        Set-Width 1180
    }

    Check 'notifications arrive with the window closed and open their chat' {
        Press 'Settings' 'Button'
        Press 'Notifications*' 'Button'
        Press 'Turn on notifications' 'Button'
        Find 'Turn off notifications' 'Button' | Out-Null
        Wait-Announced '*On for this computer*'
        Save-Screen 'notifications'
        if ((Read-Value $startup 'DroverHand') -notlike '*DroverHand.exe" --background') { throw 'The app does not start with Windows.' }
        Press 'Close notifications' 'Button'
        Open-More
        Press 'Projects' 'Button'
        $handle = [IntPtr](Get-Window).Current.NativeWindowHandle
        Close-Window $handle
        Wait-For 'the window to close' { ![Drover.Native]::IsWindowVisible($handle) } | Out-Null
        Start-Sleep -Seconds 2
        if ($app.HasExited) { throw 'The app ended with its window.' }
        Invoke-RestMethod "http://127.0.0.1:$Port/sample/finish" | Out-Host
        Wait-Server 'notify read Sample Planner'
        Start-Sleep -Seconds 2
        Save-Screen 'notification'
        # What Windows sends when the person clicks the notification.
        [Drover.Native]::PostMessageW($handle, 0x8001, [IntPtr]::Zero, [IntPtr]0x405) | Out-Null
        Wait-For 'the window to open' { [Drover.Native]::IsWindowVisible($handle) } | Out-Null
        Find 'Message*' 'Edit' | Out-Null
        Find '*northern trail is closed*' | Out-Null

        # A click does not say which notification it was, so with two chats it opens Chats, which
        # starts with the newest chat and not with the one that sent the last notification.
        Open-More
        Press 'Projects' 'Button'
        Wait-Gone 'Message*'
        Close-Window $handle
        Wait-For 'the window to close' { ![Drover.Native]::IsWindowVisible($handle) } | Out-Null
        foreach ($chat in @(1, 'Scout'), @(2, 'Archivist')) {
            Invoke-RestMethod "http://127.0.0.1:$Port/sample/finish?chat=$($chat[0])" | Out-Null
            Wait-Server "notify read Sample $($chat[1])"
            Start-Sleep -Seconds 1
        }
        [Drover.Native]::PostMessageW($handle, 0x8001, [IntPtr]::Zero, [IntPtr]0x405) | Out-Null
        Wait-For 'the window to open' { [Drover.Native]::IsWindowVisible($handle) } | Out-Null
        Find '*northern trail is closed*' | Out-Null

        # With notifications on, the button in the taskbar shows that a bot works. Only its pixels can tell.
        $replies = @(Select-String -Path $serverLog -Pattern 'reply streamed').Count
        Enter 'Message*' 'long'
        # The first click can bring the window to the front, which changes its button too.
        Click (Find 'Message*' 'Edit')
        Start-Sleep -Seconds 1
        $quiet = Read-Taskbar
        Start-Sleep -Seconds 1
        $idle = Measure-Change $quiet (Read-Taskbar)
        Click (Find 'Send' 'Button')
        Start-Sleep -Seconds 2
        # The bar moves, so one moment can miss it.
        $most = (1..4 | ForEach-Object { Measure-Change $quiet (Read-Taskbar); Start-Sleep -Milliseconds 300 } | Measure-Object -Maximum).Maximum
        Save-Screen 'run-status'
        Wait-For 'the reply to end' { @(Select-String -Path $serverLog -Pattern 'reply streamed').Count -gt $replies } | Out-Null
        Start-Sleep -Seconds 1
        $left = Measure-Change $quiet (Read-Taskbar)
        Save-Screen 'run-status-ended'
        "taskbar pixels changed: $idle before, $most while the bot worked, $left after it" | Out-Host
        if ($idle -ge 8) { throw 'The taskbar changed before the bot worked.' }
        if ($most -lt 8) { throw 'The taskbar did not show that a bot works.' }
        if ($left -ge 8) { throw 'The taskbar still shows work after the reply.' }
    }

    Check 'the app starts and ends beside the clock' {
        $handle = [IntPtr](Get-Window).Current.NativeWindowHandle
        Close-Window $handle
        Wait-For 'the window to close' { ![Drover.Native]::IsWindowVisible($handle) } | Out-Null
        # Starting the app again shows the window that is already there.
        $again = Start-Process (Join-Path $Stage 'DroverHand.exe') -PassThru
        if (!$again.WaitForExit(20000)) { throw 'A second app stayed open.' }
        Wait-For 'the window to open' { [Drover.Native]::IsWindowVisible($handle) } | Out-Null
        # The icon's menu. The message field takes Enter for itself, but not from an open menu.
        Click (Find 'Message*' 'Edit')
        [Drover.Native]::PostMessageW($handle, 0x8001, [IntPtr]::Zero, [IntPtr]0x7B) | Out-Null
        Wait-For 'the menu' { [Drover.Native]::IsWindowVisible([Drover.Native]::FindWindowW('#32768', $null)) } | Out-Null
        Save-Screen 'menu'
        # Quit is the last of the two.
        Push-Keys 0x26
        Push-Keys 0x0D
        if (!$app.WaitForExit(15000)) { throw 'Quit left the app open.' }
        # Windows starts the app before the network is there.
        Invoke-RestMethod "http://127.0.0.1:$Port/sample/offline?seconds=10" | Out-Null
        Start-App '--background'
        foreach ($second in 1..8) {
            Start-Sleep -Seconds 1
            if ($app.HasExited) { throw 'The app did not stay in the background.' }
            if (Get-Window) { throw 'The app opened its window in the background.' }
        }
        Wait-For 'the hidden app to sign in' {
            $sample = Invoke-RestMethod "http://127.0.0.1:$Port/sample/listening"
            $sample.refused -and $sample.listening
        } 60 | Out-Null
        $again = Start-Process (Join-Path $Stage 'DroverHand.exe') -PassThru
        if (!$again.WaitForExit(20000)) { throw 'A second app stayed open.' }
        Find 'Chats' 'Button' | Out-Null
        Save-Picture 'from-background'
        Press 'Settings' 'Button'
        Press 'Notifications*' 'Button'
        Press 'Turn off notifications' 'Button'
        Find 'Turn on notifications' 'Button' | Out-Null
        if (Read-Value $startup 'DroverHand') { throw 'The app still starts with Windows.' }
        Press 'Close notifications' 'Button'
    }

    Check 'a sandbox screen takes the mouse and the keyboard' {
        Open-More
        Press 'Crew' 'Button'
        Press 'Sandbox for Sample Planner' 'Button'
        Press 'View screen' 'Button'
        Click (Find 'Take control' 'Button')
        Wait-Server 'screen control true'
        $picture = Find '*screen, exclusive control'
        Start-Sleep -Seconds 1
        Save-Picture 'sandbox-screen'
        Click $picture
        Wait-Server 'screen .*"click".*"left"'
        # The middle of the picture is the middle of the sandbox's screen, which is 1024 by 768.
        $sent = (Select-String -Path $serverLog -Pattern '"click","x":(\d+),"y":(\d+)' | Select-Object -Last 1).Matches[0].Groups
        if ([Math]::Abs([int]$sent[1].Value - 512) -gt 4 -or [Math]::Abs([int]$sent[2].Value - 384) -gt 4) {
            throw "A click in the middle arrived at $($sent[1].Value),$($sent[2].Value)."
        }
        Click $picture 'right'
        Wait-Server 'screen .*"click".*"right"'
        # A drag that ends off the picture is dropped. It once ended at a wrong place in the sandbox.
        $area = $picture.Current.BoundingRectangle
        $middle = @(($area.X + $area.Width / 2), ($area.Y + 60))
        foreach ($end in @(($area.X + 40), ($area.Y - 30)), @(($middle[0] + 100), $middle[1])) {
            Move-Mouse $middle[0] $middle[1]
            [Drover.Native]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
            Start-Sleep -Milliseconds 100
            Move-Mouse $end[0] $end[1]
            [Drover.Native]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
            Start-Sleep -Milliseconds 250
        }
        Wait-Server 'screen .*"drag"'
        if (@(Select-String -Path $serverLog -Pattern '"drag"').Count -ne 1) { throw 'A drag that ended off the picture reached the sandbox.' }
        Click $picture
        $top = $picture.Current.BoundingRectangle.Y
        Turn-Wheel 1
        Wait-Server 'screen .*"scroll".*"up"'
        Turn-Wheel -1
        Wait-Server 'screen .*"scroll".*"down"'
        [Drover.Native]::keybd_event(0x10, 0, 0, [UIntPtr]::Zero)
        Turn-Wheel -1
        [Drover.Native]::keybd_event(0x10, 0, 2, [UIntPtr]::Zero)
        Wait-Server 'screen .*"scroll".*"right"'
        if ((Find '*screen, exclusive control').Current.BoundingRectangle.Y -ne $top) { throw 'The page scrolled with the sandbox.' }
        # The first letter and quick ones were once sent twice.
        foreach ($key in 0x41, 0x42, 0x43) { [Drover.Native]::keybd_event($key, 0, 0, [UIntPtr]::Zero); [Drover.Native]::keybd_event($key, 0, 2, [UIntPtr]::Zero) }
        Wait-Server 'screen .*"type".*"c"'
        $typed = (Select-String -Path $serverLog -Pattern '"kind":"type","text":"(.*)"').Matches | ForEach-Object { $_.Groups[1].Value }
        if (($typed -join '') -cne 'abc') { throw "Typing abc sent '$($typed -join "', '")'." }
        Push-Keys 0x11, 0x43
        Wait-Server 'screen .*"key".*"ctrl","c"'
        Push-Keys 0x25
        Wait-Server 'screen .*"key".*"left"'
        Push-Keys 0x0D
        Wait-Server 'screen .*"key".*"enter"'
        [Windows.Forms.Clipboard]::SetText('pasted into the sandbox')
        Push-Keys 0x11, 0x56
        Wait-Server 'screen .*"type".*"pasted into the sandbox"'
        Push-Keys 0x11, 0x10, 0x7B
        Wait-Server 'screen control false'
        # The page scrolls again once the picture gives the wheel back. The keyboard above it is gone.
        Find '*screen, view only' | Out-Null
        Start-Sleep -Seconds 1
        $top = (Find '*screen, view only').Current.BoundingRectangle.Y
        1..4 | ForEach-Object { Turn-Wheel -1 }
        Wait-For 'the page to scroll' { (Find '*screen, view only').Current.BoundingRectangle.Y -lt $top } | Out-Null
    }

    Check 'a sandbox screen in a dialog takes the mouse wheel' {
        Press 'Runs' 'Button'
        Press 'Waiting for me' 'Button'
        Press '*Sample Planner*computer.handover*' 'Button'
        Press 'Take over screen' 'Button'
        $picture = Find '*screen, exclusive control'
        $clicks = @(Select-String -Path $serverLog -Pattern '"click"').Count
        $before = @(Select-String -Path $serverLog -Pattern '"scroll"').Count
        Start-Sleep -Seconds 1
        Save-Screen 'sandbox-dialog'
        # The dialog can cut off the lower part of the picture.
        $area = $picture.Current.BoundingRectangle
        Move-Mouse ($area.X + $area.Width / 2) ($area.Y + 20)
        Push-Mouse
        Wait-For 'the click to reach the sandbox' { @(Select-String -Path $serverLog -Pattern '"click"').Count -gt $clicks } | Out-Null
        $sent = (Select-String -Path $serverLog -Pattern '"click","x":(\d+),"y":(\d+)' | Select-Object -Last 1).Matches[0].Groups
        $down = 20 * 1024 / $area.Width
        if ([Math]::Abs([int]$sent[1].Value - 512) -gt 4 -or [Math]::Abs([int]$sent[2].Value - $down) -gt 4) {
            throw "A click at 512,$down arrived at $($sent[1].Value),$($sent[2].Value)."
        }
        Turn-Wheel 1
        Wait-For 'the wheel to reach the sandbox' { @(Select-String -Path $serverLog -Pattern '"scroll"').Count -gt $before } | Out-Null
        Press 'Hand back as done' 'Button'
        Wait-Server 'handed back true'
        Press 'Close runs' 'Button'
    }

    Check 'a shared folder is read, an app needs permission and closing the window ends both' {
        Press 'Settings' 'Button'
        Press 'Notifications*' 'Button'
        Press 'Turn on notifications' 'Button'
        Find 'Turn off notifications' 'Button' | Out-Null
        Press 'Close notifications' 'Button'
        $folder = New-Item (Join-Path $env:TEMP 'drover-shared') -ItemType Directory -Force
        [IO.File]::WriteAllText("$folder\shared.txt", 'words from this computer')
        Open-More
        Press 'Computers' 'Button'
        # The journey before this one paired the computer with a server that is gone.
        Press 'Remove pairing' 'Button'
        Find 'Remove this pairing?*' | Out-Null
        Press 'Remove pairing' 'Button'
        Press 'Pair this computer' 'Button'
        Press 'Add a folder' 'Button'
        Answer-Dialog '1152' "$folder"
        # Windows may shorten the names in the path of the temporary folder.
        Find 'Do not share *drover-shared' 'Button' | Out-Null
        Press 'Screen' 'Button'
        Press 'Start sharing' 'Button'
        Press 'Share these folders' 'Button'
        Wait-Server 'result read_file .*words from this computer' 120
        Press 'Allow in this chat' 'Button'
        Wait-Server 'result screen_open .*"done":true' 60
        Save-Screen 'folder-and-app'
        $handle = [IntPtr](Get-Window).Current.NativeWindowHandle
        Close-Window $handle
        Wait-For 'the window to close' { ![Drover.Native]::IsWindowVisible($handle) } | Out-Null
        Start-Sleep -Seconds 3
        $again = Start-Process (Join-Path $Stage 'DroverHand.exe') -PassThru
        if (!$again.WaitForExit(20000)) { throw 'A second app stayed open.' }
        Find 'Stopped. No access is active.' | Out-Null
        Press 'Settings' 'Button'
        Press 'Notifications*' 'Button'
        Press 'Turn off notifications' 'Button'
        Find 'Turn on notifications' 'Button' | Out-Null
        Press 'Close notifications' 'Button'
    }

    Press 'Settings' 'Button'
    Press 'Sign out' 'Button'
    Find 'Server address' | Out-Null
    if ($problems.Count) { throw "$($problems.Count) checks failed:`n$($problems -join "`n")" }
}
finally {
    Write-Output 'Announcements:'
    [Drover.Listener]::Heard | Select-Object -Last 40 | Out-Host
    Stop-Everything
}
