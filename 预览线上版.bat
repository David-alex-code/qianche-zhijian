@echo off
cd /d "%~dp0"
set APP_PUBLIC=1
set APP_DEV=1
set PORT=8790
python -X utf8 app\server.py --open
pause
