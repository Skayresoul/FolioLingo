@echo off
setlocal DisableDelayedExpansion
set "FOLIOLINGO_SETUP_BATCH=1"
set "stage="
if /I "%~1"=="--help" set "stage=--deps-only"
if /I "%~1"=="-h" set "stage=--deps-only"
call "%~dp0Setup-Python.cmd" %stage% 1>&2
if errorlevel 1 exit /b 1
"%~dp0.venv\Scripts\python.exe" -I -X utf8 "%~dp0packaging\launch.py" cli %*
exit /b %errorlevel%
