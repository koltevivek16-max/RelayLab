@echo off
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
  python -m relay
) else (
  py -3 -m relay
)
pause
