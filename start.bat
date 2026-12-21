@echo off
rem Starts the calendar server hidden and opens the desktop window.
cd /d "%~dp0"
start "" pythonw "%~dp0desktop.py"
