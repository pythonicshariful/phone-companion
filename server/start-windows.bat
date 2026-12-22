@echo off
cd /d %~dp0
echo Phone Companion Server starting...
echo Dashboard: http://localhost:8766
python server.py
pause
