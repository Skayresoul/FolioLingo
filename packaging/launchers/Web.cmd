@echo off
setlocal DisableDelayedExpansion
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Run Setup-Python.cmd first.
    pause
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -I -X utf8 "%~dp0packaging\launch.py" web
if errorlevel 1 pause
