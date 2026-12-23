@echo off
setlocal EnableExtensions
cd /d "%~dp0"
echo Installing DocReady Offline without internet...
py -3.15 -c "import sys,struct; assert sys.version_info[:2]==(3,15); assert struct.calcsize('P')==8; print('CPython 3.15 x64 confirmed')"
if errorlevel 1 exit /b 1
if not exist wheelhouse\*.whl (
  echo ERROR: wheelhouse is empty. Run prepare_wheelhouse_py315.bat on an internet-connected CPython 3.15 x64 machine first.
  exit /b 2
)
if not exist .venv py -3.15 -m venv .venv
if errorlevel 1 exit /b 1
.venv\Scripts\python -m pip install --no-index --find-links=wheelhouse -r requirements-py315-win_amd64.txt
if errorlevel 1 exit /b 3
echo Offline installation completed.
echo Start desktop: start_desktop.bat
echo Start web:     start_web.bat
