@echo off
rem Double-click: turn the daily insta-agent run on.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scheduler.ps1" on
pause
