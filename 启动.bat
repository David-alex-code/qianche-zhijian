@echo off
cd /d "%~dp0"
python -X utf8 app\server.py --open
pause
