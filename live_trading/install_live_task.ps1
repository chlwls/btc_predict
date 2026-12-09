# Registers the "BTC_Live" task: runs run_live.bat every day at 10:20 (local time, KST).
# The daily signal is the Binance 00:00 UTC hourly bar, which closes at 10:00 KST,
# so the bot cannot trade earlier than that (it would see stale data and skip the day).
# Run once in PowerShell (as Administrator):
#   powershell -ExecutionPolicy Bypass -File .\install_live_task.ps1
# Remove:  Unregister-ScheduledTask -TaskName BTC_Live -Confirm:$false
$bat = Join-Path $PSScriptRoot "run_live.bat"
$action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Daily -At "10:20"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -WakeToRun -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "BTC_Live" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName "BTC_Live" | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime
