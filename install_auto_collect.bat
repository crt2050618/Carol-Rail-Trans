@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [ERROR] .venv not found. Please run start_app.bat at least once first.
    pause
    exit /b 1
)

echo Registering Windows Scheduled Task: AeroPattern_AutoCollect
echo Schedule: Runs silently every 60 minutes (works on battery too), 0 MB idle RAM, 30-day rolling cleanup.
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$workDir = (Get-Location).Path; " ^
  "$pyw = Join-Path $workDir '.venv\Scripts\pythonw.exe'; " ^
  "$script = Join-Path $workDir 'collect_once.py'; " ^
  "$action = New-ScheduledTaskAction -Execute $pyw -Argument ('\"' + $script + '\" scheduled_task') -WorkingDirectory $workDir; " ^
  "$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Hours 1); " ^
  "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew; " ^
  "$settings.Priority=6;" ^
  "Register-ScheduledTask -TaskName 'AeroPattern_AutoCollect' -Action $action -Trigger $trigger -Settings $settings -Description 'AeroPattern hourly real ADS-B collector (0 MB idle RAM)' -Force | Out-Null"

if errorlevel 1 (
    echo [ERROR] Failed to register scheduled task.
) else (
    echo [OK] Scheduled task "AeroPattern_AutoCollect" installed successfully!
    echo      You can remove it anytime by running uninstall_auto_collect.bat.
)
echo.
pause
