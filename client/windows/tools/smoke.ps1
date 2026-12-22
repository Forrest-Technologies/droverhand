# Starts the staged app, waits for the first screen and saves a picture of it.
param([Parameter(Mandatory)][string]$Stage, [Parameter(Mandatory)][string]$Picture)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing, System.Windows.Forms, UIAutomationClient, UIAutomationTypes

$app = Start-Process (Join-Path $Stage 'DroverHand.exe') -PassThru
try {
    $names = @()
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
        if ($app.HasExited) { throw "DroverHand exited with $('0x{0:X8}' -f $app.ExitCode)." }
        $match = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ProcessIdProperty, $app.Id)
        $window = [Windows.Automation.AutomationElement]::RootElement.FindFirst('Children', $match)
        if (!$window) { continue }
        $names = @($window.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition) |
            ForEach-Object { "$($_.Current.ControlType.ProgrammaticName): $($_.Current.Name)" } | Where-Object { $_ -notmatch ': $' })
        if ($names -match 'Edit: |Button: (?!Close|Minimize|Maximize|Restore)') { break }
    }
    Start-Sleep -Seconds 2
    $bounds = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bitmap = [Drawing.Bitmap]::new($bounds.Width, $bounds.Height)
    [Drawing.Graphics]::FromImage($bitmap).CopyFromScreen($bounds.Location, [Drawing.Point]::Empty, $bounds.Size)
    $bitmap.Save($Picture)
    $names | Select-Object -First 60 | Write-Output
    if (!($names -match 'Edit: |Button: (?!Close|Minimize|Maximize|Restore)')) { throw 'The first screen did not appear.' }
}
finally {
    if (!$app.HasExited) { Stop-Process $app -Force }
}
