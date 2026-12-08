@echo off
cd /d "%~dp0"
python -B manage.py ensure-config
if errorlevel 1 (
  pause
  exit /b 1
)
python -B manage.py start
python -B manage.py start-web
start "" "http://localhost:8099/"
