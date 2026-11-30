@echo off
chcp 65001 >nul
echo === MES refresh ===
echo 1) In Chrome open the MES, press F12, Network tab, click any request,
echo    copy the value after "authorization:" in Request Headers.
set /p MES_TOKEN=Paste token here and press Enter: 
python mes_fetch.py
if errorlevel 1 goto end
python mes_prepare.py
echo.
echo Done. Now open simulator.html in Chrome and upload schedule_input.csv in section 5.
start "" simulator.html
:end
pause
