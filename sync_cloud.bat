@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Syncing 24/7 GitHub Actions cloud snapshots into local database...
".venv\Scripts\python.exe" -c "from backend.database import init_db; from backend.services.cloud_sync import sync_cloud_data; init_db(); r = sync_cloud_data(pull_git=True); print(r['summary'])"
echo.
pause
