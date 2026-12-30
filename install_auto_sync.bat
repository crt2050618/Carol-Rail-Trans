@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" exit /b 1
powershell.exe -NoProfile -Command ^
 "$ErrorActionPreference='Stop'; $dir=(Get-Location).Path; $user=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name;" ^
 "$action=New-ScheduledTaskAction -Execute (Join-Path $dir '.venv\Scripts\pythonw.exe') -Argument 'auto_sync.py' -WorkingDirectory $dir;" ^
 "$login=New-ScheduledTaskTrigger -AtLogOn -User $user;" ^
 "$timer=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(10) -RepetitionInterval (New-TimeSpan -Minutes 10);" ^
 "$settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 9);" ^
 "$settings.Priority=6;" ^
 "Register-ScheduledTask -TaskName 'AeroPattern_AutoSync' -Action $action -Trigger @($login,$timer) -Settings $settings -User $user -RunLevel Limited -Force | Out-Null;" ^
 "Start-ScheduledTask -TaskName 'AeroPattern_AutoSync'"
if errorlevel 1 exit /b 1
echo AeroPattern_AutoSync started. Status: data\auto_sync\status.json
