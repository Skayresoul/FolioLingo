@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"
where py.exe >nul 2>&1
if errorlevel 1 goto usepython
py.exe -3 -I -X utf8 "%~dp0packaging\bootstrap.py" %*
goto result
:usepython
python.exe -I -X utf8 "%~dp0packaging\bootstrap.py" %*
:result
if not errorlevel 1 exit /b 0
echo Please install 64-bit Python 3.11+ with venv and pip, then retry Setup-Python.cmd.
if not defined FOLIOLINGO_SETUP_BATCH pause
exit /b 1
