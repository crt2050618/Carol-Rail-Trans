@echo off
chcp 65001 >nul
echo Removing Windows Scheduled Task: AeroPattern_AutoCollect ...
schtasks /Delete /F /TN "AeroPattern_AutoCollect"
if errorlevel 1 (
    echo [INFO] Task was not found or could not be removed.
) else (
    echo [OK] Scheduled task removed cleanly.
)
echo.
pause
