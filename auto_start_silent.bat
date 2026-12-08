@echo off
cd /d "%~dp0"
python -B manage.py start
python -B manage.py start-web
