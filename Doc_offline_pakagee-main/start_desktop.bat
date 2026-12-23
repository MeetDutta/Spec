@echo off
setlocal EnableExtensions
cd /d "%~dp0"
echo Starting DocReady Offline Desktop...
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" main.py
) else (
  py -3.15 -c "import sys; assert sys.version_info[:2] == (3,15), 'Python 3.15.x is required'"
  if errorlevel 1 (
    echo ERROR: Python 3.15 is not available. Run install_offline.bat first.
    pause
    exit /b 1
  )
  py -3.15 main.py
)
if errorlevel 1 (
  echo.
  echo Desktop application exited with an error. Check the message above.
  pause
  exit /b 1
)
