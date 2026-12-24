# GitHub's ARM64 computers show the privacy questions of a new Windows account over the whole
# desktop, where they would take every click and key.
# They also open the setup of Linux over the app, more than once. Windows then runs a command that
# ends at once in its place. These settings are for the whole computer, so only GitHub's get them.
if ($env:GITHUB_ACTIONS -eq 'true' -and $env:RUNNER_ENVIRONMENT -eq 'github-hosted') {
    New-Item 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\OOBE' -Force | New-ItemProperty -Name DisablePrivacyExperience -Value 1 -Force | Out-Null
    New-Item 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\wsl.exe' -Force |
        New-ItemProperty -Name Debugger -Value "$env:SystemRoot\System32\cmd.exe /c rem" -Force | Out-Null
    Get-Process WWAHost, UserOOBEBroker, CloudExperienceHost* -ErrorAction SilentlyContinue | Stop-Process -Force -PassThru | ForEach-Object { "closed $($_.Name)" }
    Start-Sleep -Seconds 2
    # The Start menu opens behind those questions and ignores Esc. Windows starts it again, closed.
    Get-Process StartMenuExperienceHost -ErrorAction SilentlyContinue | Stop-Process -Force
    Get-Process wsl, SystemPropertiesPerformance -ErrorAction SilentlyContinue | Stop-Process -Force -PassThru | ForEach-Object { "closed $($_.Name)" }
    Start-Sleep -Seconds 2
}
