# Checks a call with a moving avatar, dictation and read aloud in the installed app. The test
# computers have no sound device, so the app starts from voice-check.js. Everything else is real.
param(
    [Parameter(Mandatory)][string]$Stage,
    [Parameter(Mandatory)][string]$Pictures,
    [int]$Port = 18082
)
$Mode = 'light'
. (Join-Path $PSScriptRoot 'app.ps1')

# Three plain colors, each in a wide and a tall picture, so a picture that stops or is stretched is easy to see.
$env:SAMPLE_FACES = (New-Item (Join-Path $env:TEMP 'drover-faces') -ItemType Directory -Force).FullName
foreach ($shape in @{ Name = 'wide'; Width = 640; Height = 360 }, @{ Name = 'tall'; Width = 360; Height = 640 }) {
    foreach ($color in 'Red', 'Green', 'Blue') {
        $bitmap = [Drawing.Bitmap]::new($shape.Width, $shape.Height)
        $graphics = [Drawing.Graphics]::FromImage($bitmap)
        $graphics.Clear([Drawing.Color]::$color)
        $bitmap.Save("$env:SAMPLE_FACES\$($shape.Name)-$color.jpg", [Drawing.Imaging.ImageFormat]::Jpeg)
        $graphics.Dispose()
        $bitmap.Dispose()
    }
}

function Read-Screen([int]$X, [int]$Y) {
    $dot = [Drawing.Bitmap]::new(1, 1)
    $graphics = [Drawing.Graphics]::FromImage($dot)
    $graphics.CopyFromScreen($X, $Y, 0, 0, $dot.Size)
    $color = $dot.GetPixel(0, 0)
    $graphics.Dispose()
    $dot.Dispose()
    if ($color.R -gt 180 -and $color.G -lt 80 -and $color.B -lt 80) { 'red' }
    elseif ($color.G -gt 90 -and $color.R -lt 80 -and $color.B -lt 80) { 'green' }
    elseif ($color.B -gt 180 -and $color.R -lt 80 -and $color.G -lt 80) { 'blue' }
    else { 'none' }
}

# Which colors a place on the avatar shows within a few seconds.
function Watch-Avatar([double]$Across, [double]$Down) {
    $area = (Find 'Live avatar' 'Image').Current.BoundingRectangle
    $seen = foreach ($look in 1..40) {
        Read-Screen ($area.X + $area.Width * $Across) ($area.Y + $area.Height * $Down)
        Start-Sleep -Milliseconds 100
    }
    ($seen | Sort-Object -Unique) -join ' '
}

$bundle = Join-Path $Stage 'Bundle\index.windows.bundle'
$shipped = Join-Path $env:TEMP 'index.windows.bundle'
Copy-Item $bundle $shipped -Force
try {
    [Drover.Native]::SystemParametersInfoW(0x1043, 0, [IntPtr]1, 3) | Out-Null
    $check = Join-Path $env:TEMP 'drover-voice\index.windows.bundle'
    node (Join-Path $PSScriptRoot '..\bundle.cjs') $check (Join-Path $PSScriptRoot 'voice-check.js')
    if ($LASTEXITCODE) { throw 'The voice check could not be bundled.' }
    Copy-Item $check $bundle -Force
    Start-Sample 'voice'
    Start-App
    Enter 'Server address' "http://127.0.0.1:$Port"
    Press 'Connect' 'Button'
    Enter 'Email address' 'sample@example.test'
    Enter 'Password' 'sample-password'
    Press 'Sign in' 'Button'
    Press 'Chats' 'Button'
    Press '*Sample Planner*' 'Button'
    Find '*northern trail is closed*' | Out-Null

    Press 'Record a message' 'Button'
    Find 'Recording' | Out-Null
    Start-Sleep -Seconds 2
    Save-Picture 'recording'
    Press 'Stop recording' 'Button'
    Wait-Server 'transcribed [1-9]\d* ms'
    Wait-For 'the spoken words in the message field' {
        (Find 'Message*' 'Edit').GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value -like '*Is the southern loop open?*'
    } | Out-Null
    Enter 'Message*' ''

    # Windows decodes the spoken file. A failure would bring the button back at once.
    Press 'Read aloud' 'Button'
    Find 'Stop reading' 'Button' | Out-Null
    Wait-Server 'spoken'
    Start-Sleep -Seconds 1
    Find 'Stop reading' 'Button' | Out-Null
    Find 'Read aloud' 'Button' | Out-Null

    Press 'Call Sample Planner' 'Button'
    Wait-Server 'call heard the microphone'
    Find '*The southern loop is open.*' | Out-Null
    Save-Picture 'call'
    Press 'Show live avatar' 'Button'
    $wide = Watch-Avatar 0.5 0.5
    Save-Screen 'call-avatar'
    if ($wide -notlike '*blue green*red*') { throw "The avatar did not move. It showed $wide." }
    Wait-Server 'call avatar_ack'
    Wait-Server 'call faces are tall now'
    Start-Sleep -Seconds 1
    $tall = Watch-Avatar 0.5 0.5
    Save-Screen 'call-avatar-tall'
    if ($tall -notlike '*blue green*red*') { throw "The avatar stopped when its size changed. It showed $tall." }
    # A tall picture leaves the sides of a wide place empty. A stretched one fills them.
    $area = (Find 'Live avatar' 'Image').Current.BoundingRectangle
    if ($area.Width -gt $area.Height -and (Watch-Avatar 0.05 0.5) -match 'red|green|blue') { throw 'The tall avatar was stretched.' }
    Press 'Hide live avatar' 'Button'
    Wait-Server 'call video_off'
    Press 'Mute' 'Button'
    Find 'Unmute' 'Button' | Out-Null
    Press 'Hang up' 'Button'
    Wait-Server 'call closed'
    Find 'Message*' 'Edit' | Out-Null
    Press 'Settings' 'Button'
    Press 'Sign out' 'Button'
    Find 'Server address' | Out-Null
}
finally {
    Stop-Everything
    Copy-Item $shipped $bundle -Force
}
