@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Running two-way sync between PC local SQLite and GitHub Phone Cloud Edition...
".venv\Scripts\python.exe" -c "from backend.database import init_db; from backend.services.cloud_sync import sync_cloud_data; init_db(); r = sync_cloud_data(pull_git=True, push_git=True); print(r['summary'])"
echo.
pause
