@echo off
rem Starts the calendar server in the background without a console window.
cd /d "%~dp0"
start "" pythonw "%~dp0server.py" --http
