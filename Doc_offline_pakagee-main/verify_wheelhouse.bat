@echo off
setlocal EnableExtensions
cd /d "%~dp0"
echo Verifying CPython 3.15 x64 wheelhouse...
if not defined DOCREADY_PYTHON set "DOCREADY_PYTHON=py -3.15"
%DOCREADY_PYTHON% -c "import sys,struct; assert sys.version_info[:2]==(3,15); assert struct.calcsize('P')==8; print(sys.version)"
if errorlevel 1 exit /b 1
if not exist wheelhouse\*.whl (
  echo ERROR: No .whl files found in wheelhouse.
  exit /b 2
)
if exist .verify_venv rmdir /s /q .verify_venv
%DOCREADY_PYTHON% -m venv .verify_venv
if errorlevel 1 exit /b 1
.verify_venv\Scripts\python -m pip install --no-index --find-links=wheelhouse -r requirements-py315-win_amd64.txt
if errorlevel 1 (
  echo ERROR: Offline dependency installation failed.
  exit /b 3
)
.verify_venv\Scripts\python -c "import fastapi,uvicorn,jinja2,multipart,itsdangerous,docx,pymupdf,openpyxl,PySide6,numpy,pandas,sklearn; print('All runtime imports passed.')"
if errorlevel 1 exit /b 4
.verify_venv\Scripts\python -m compileall -q .
if errorlevel 1 exit /b 5
.verify_venv\Scripts\python -m pip install --no-index --find-links=wheelhouse -r requirements-test.txt
if errorlevel 1 (
  echo ERROR: Offline test-tool installation failed. Rebuild the complete wheelhouse.
  exit /b 3
)
.verify_venv\Scripts\python -m pytest -q
if errorlevel 1 exit /b 6
echo Wheelhouse, imports, compilation and test suite verified on this Windows host.
exit /b 0
