@echo off
chcp 65001 >nul
echo Stopping and removing AeroPattern_WebServer autostart task...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Stop-ScheduledTask -TaskName 'AeroPattern_WebServer' -ErrorAction SilentlyContinue; " ^
  "Unregister-ScheduledTask -TaskName 'AeroPattern_WebServer' -Confirm:$false -ErrorAction SilentlyContinue; " ^
  "$conns = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue; " ^
  "foreach ($c in $conns) { Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue }"
echo [OK] Local web server stopped and autostart removed.
echo (You can still launch it anytime via start_app.bat.)
pause
