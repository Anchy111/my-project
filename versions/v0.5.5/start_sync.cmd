@echo off
cd /d "%~dp0"
python -c "import socket; s=socket.socket(); exit(s.connect_ex(('127.0.0.1',5810)))"
if not errorlevel 1 (
  start "" "http://127.0.0.1:5810/"
  exit /b
)
python monitor.py --open
pause
