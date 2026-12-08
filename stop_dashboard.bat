@echo off
cd /d "%~dp0"
python -B manage.py stop-all
timeout /t 2 >nul
