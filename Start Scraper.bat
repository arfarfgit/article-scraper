@echo off
setlocal
cd /d "%~dp0"

where pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pythonw.exe "%~dp0app.py"
    goto :eof
)

where py.exe >nul 2>nul
if not errorlevel 1 (
    start "" py.exe -3 "%~dp0app.py"
    goto :eof
)

echo Python was not found on PATH.
echo Install Python 3.10+ from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" during setup.
echo.
pause
