$ErrorActionPreference = "Stop"
$TaskName = "DotNetJobAgent_Every5Min"
$BatPath = "f:\job agent\run_every_5min.bat"
$FullUser = "$env:USERDOMAIN\$env:USERNAME"

$Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$BatPath`"" -WorkingDirectory "f:\job agent"
# Repeat every 5 minutes indefinitely (3650 days ~10 years) starting 1 minute from now.
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
$Registered = Get-ScheduledTask -TaskName $TaskName
Write-Host "Registered 5-minute background task: $($Registered.TaskName) (State: $($Registered.State))"
Write-Host "Logs:   f:\job agent\output\scheduler.log"
Write-Host "Inbox:  Drop .txt/.md/.json JDs into f:\job agent\data\inbox\ for immediate processing on next 5-min tick"
Write-Host "Remove: Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"
