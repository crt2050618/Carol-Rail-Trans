@echo off
chcp 65001 >nul
cd /d "%~dp0"
title AeroPattern - Flight Pattern Radar

echo ==================================================
echo   AeroPattern - Flight Pattern Radar (Local Web)
echo ==================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating Python virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Python not found. Please install Python 3.11+ first.
        pause
        exit /b 1
    )
    echo [2/2] Installing dependencies...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

echo   PC Browser    : http://127.0.0.1:8000
for /f "usebackq delims=" %%I in (`powershell -NoProfile -Command "(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -notlike '198.18.*' -and $_.InterfaceAlias -notlike '*vEthernet*' } | Select-Object -First 1 -ExpandProperty IPAddress)"`) do (
    echo   Phone (Wi-Fi) : http://%%I:8000
)
echo.
echo Keep this window open while using the app. Press Ctrl+C to stop.
echo (Tip: Only use LAN access on trusted Wi-Fi; allow Windows Firewall prompt if shown.)
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"
".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
pause
