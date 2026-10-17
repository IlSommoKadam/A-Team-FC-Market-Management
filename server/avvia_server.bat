@echo off
title A-Team FC Market - server
cd /d "%~dp0"
start "" http://127.0.0.1:8765
py fcmarket_server.py --port 8765
pause
