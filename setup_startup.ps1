$ErrorActionPreference = "Stop"
$TaskName = "DotNetJobAgent_OnLogon"
$BatPath = "f:\job agent\run_on_startup.bat"
$FullUser = "$env:USERDOMAIN\$env:USERNAME"

$Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$BatPath`"" -WorkingDirectory "f:\job agent"
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $FullUser
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 20)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
$Registered = Get-ScheduledTask -TaskName $TaskName
Write-Host "Registered Windows startup task: $($Registered.TaskName) (State: $($Registered.State))"
Write-Host "To run it once right now:  Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "To remove it later:        Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"
Write-Host "Logs are saved to:         f:\job agent\output\startup.log"
