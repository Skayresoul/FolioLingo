@echo off
setlocal DisableDelayedExpansion
call "%~dp0Setup-Python.cmd"
if errorlevel 1 exit /b 1
"%~dp0.venv\Scripts\python.exe" -I -X utf8 "%~dp0packaging\launch.py" web
if errorlevel 1 pause
