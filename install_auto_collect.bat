@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PYW=%~dp0.venv\Scripts\pythonw.exe"
set "SCRIPT=%~dp0collect_once.py"

if not exist "%PYW%" (
    echo [ERROR] .venv not found. Please run start_app.bat at least once first.
    pause
    exit /b 1
)

echo Registering Windows Scheduled Task: AeroPattern_AutoCollect
echo Schedule: Runs silently every 60 minutes, takes ~5 seconds, uses 0 MB idle RAM.
echo.

schtasks /Create /F /SC HOURLY /MO 1 /TN "AeroPattern_AutoCollect" /TR "\"%PYW%\" \"%SCRIPT%\" scheduled_task"

if errorlevel 1 (
    echo [ERROR] Failed to register scheduled task. Try right-clicking -> Run as administrator.
) else (
    echo [OK] Scheduled task "AeroPattern_AutoCollect" installed successfully!
    echo      You can remove it anytime by running uninstall_auto_collect.bat.
)
echo.
pause
