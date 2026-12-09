# Registers the "BTC_Guard" task: starts run_guard.bat at logon and restarts it if it stops.
# Run once in PowerShell (as Administrator):
#   powershell -ExecutionPolicy Bypass -File .\install_guard_task.ps1
# Remove:  Unregister-ScheduledTask -TaskName BTC_Guard -Confirm:$false
$bat = Join-Path $PSScriptRoot "run_guard.bat"
$action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "BTC_Guard" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName "BTC_Guard"
Get-ScheduledTask -TaskName "BTC_Guard" | Select-Object TaskName, State
