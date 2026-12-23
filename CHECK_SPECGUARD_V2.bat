@echo off
setlocal
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
cd /d "%APP_DIR%"

set "PYTHON_EXE=%APP_DIR%\environment\env\python.exe"
if not exist "%PYTHON_EXE%" (
    if exist "%APP_DIR%\SpecGuard-Offline-Conda\environment\env\python.exe" (
        set "PYTHON_EXE=%APP_DIR%\SpecGuard-Offline-Conda\environment\env\python.exe"
    )
)

echo === SpecGuard v2 Health Check ===
if exist "%PYTHON_EXE%" (
    echo [OK] Bundled Python: %PYTHON_EXE%
    "%PYTHON_EXE%" -c "import sys; print('Python', sys.version)"
    "%PYTHON_EXE%" -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8765/health/ready', timeout=5).read().decode())"
) else (
    echo [ERROR] Bundled Python runtime not found.
    exit /b 1
)
endlocal
