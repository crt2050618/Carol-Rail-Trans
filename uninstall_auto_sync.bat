@echo off
powershell.exe -NoProfile -Command "Unregister-ScheduledTask -TaskName 'AeroPattern_AutoSync' -Confirm:$false -ErrorAction Stop"
