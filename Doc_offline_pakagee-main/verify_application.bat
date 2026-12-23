@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Create/install .venv first using install_offline.bat
  exit /b 1
)
.venv\Scripts\python -m compileall -q .
if errorlevel 1 exit /b 2
.venv\Scripts\python -m pytest -q
if errorlevel 1 exit /b 3
.venv\Scripts\python -c "import app,main,engines.suite,parsers,exporter,format_profiler,profile_checker,ml_checker,llm_resolver,sqlite_sessions; print('All application modules imported.')"
if errorlevel 1 exit /b 4
echo Application verification passed.
