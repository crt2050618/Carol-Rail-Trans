@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [ERROR] .venv not found. Please run start_app.bat at least once first.
    pause
    exit /b 1
)

echo Registering Windows Scheduled Task: AeroPattern_WebServer
echo Behavior: Starts silently at Windows logon (no console window), serves http://127.0.0.1:8000
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$workDir = (Get-Location).Path; " ^
  "$pyw = Join-Path $workDir '.venv\Scripts\pythonw.exe'; " ^
  "$script = Join-Path $workDir 'run_server_silent.py'; " ^
  "$action = New-ScheduledTaskAction -Execute $pyw -Argument ('\"' + $script + '\"') -WorkingDirectory $workDir; " ^
  "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; " ^
  "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1); $settings.Priority=6; " ^
  "Register-ScheduledTask -TaskName 'AeroPattern_WebServer' -Action $action -Trigger $trigger -Settings $settings -Description 'AeroPattern local web server (silent logon autostart on port 8000)' -Force | Out-Null; " ^
  "Start-ScheduledTask -TaskName 'AeroPattern_WebServer'"

if errorlevel 1 (
    echo [ERROR] Failed to register scheduled task. Try running as Administrator if needed.
) else (
    echo [OK] Scheduled task "AeroPattern_WebServer" installed and started!
    echo      Web URL : http://127.0.0.1:8000
    echo      To stop and remove autostart anytime, run stop_web_server.bat.
)
echo.
pause
