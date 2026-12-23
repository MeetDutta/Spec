@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if not exist "data" mkdir "data"
if exist ".venv\Scripts\python.exe" (
  set "PYTHON=.venv\Scripts\python.exe"
  goto :run
)
py -3.15 -c "import sys; assert sys.version_info[:2] == (3,15), 'Python 3.15.x is required'"
if errorlevel 1 (
  echo ERROR: Python 3.15 is required. Run install_offline.bat first.
  pause
  exit /b 1
)
set "PYTHON=py -3.15"
:run
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -c "import sys; assert sys.version_info[:2] == (3,15)"
) else (
  py -3.15 -c "import sys; assert sys.version_info[:2] == (3,15)"
)
if errorlevel 1 exit /b 1
echo Starting DocReady Offline Web App on http://127.0.0.1:8000
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m uvicorn app:app --host 127.0.0.1 --port 8000
) else (
  py -3.15 -m uvicorn app:app --host 127.0.0.1 --port 8000
)
if errorlevel 1 (
  echo.
  echo Startup failed. Check requirements and Python version.
  pause
  exit /b 1
)
