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

echo Starting local web server at http://127.0.0.1:8000 ...
echo Keep this window open while using the app. Press Ctrl+C to stop.
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"
".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
pause
