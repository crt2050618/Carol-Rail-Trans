@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Running one-shot free ADS-B radar capture for watchlist...
".venv\Scripts\python.exe" collect_once.py manual_bat
echo.
pause
