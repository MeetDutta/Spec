@echo off
REM ==============================================================================
REM SpecGuard — Production Offline Launcher (Windows x64 Conda-Pack Deployment)
REM Starts the local FastAPI web server on 0.0.0.0:8765
REM Conforms strictly to agent_rules/01_ARCHITECTURE_AND_CONDA_PACK_MECHANICS.md
REM and agent_rules/05_OFFLINE_DEPLOYMENT_AND_REFRESH_RULES.md
REM ==============================================================================

setlocal enabledelayedexpansion
set "SCRIPT_DIR=%~dp0"
set "ENV_DIR=%SCRIPT_DIR%environment\env"
set "TARBALL=%SCRIPT_DIR%environment\specguard-conda.tar.gz"
set "PYTHON_EXE=%ENV_DIR%\python.exe"
set "UNPACK_EXE=%ENV_DIR%\Scripts\conda-unpack.exe"
set "UNPACK_MARKER=%ENV_DIR%\.unpacked"

if exist "%SCRIPT_DIR%app\app.py" (
    set "APP_DIR=%SCRIPT_DIR%app"
) else (
    set "APP_DIR=%SCRIPT_DIR%"
)
set "DATA_DIR=%SCRIPT_DIR%data"

echo ==============================================================================
echo   SpecGuard -- Production Offline Platform Launcher (Windows x64)
echo ==============================================================================

REM [1/4] Environment Extraction & Prefix Relocation (Rule 01, 02, 05)
if not exist "%PYTHON_EXE%" (
    if exist "%TARBALL%" (
        echo [1/4] Extracting packed Conda environment (first run, please wait)...
        if not exist "%ENV_DIR%" mkdir "%ENV_DIR%" 2>nul
        tar -xzf "%TARBALL%" -C "%ENV_DIR%"
        if errorlevel 1 (
            echo [ERROR] Failed to extract %TARBALL%. Archive may be corrupted.
            pause
            exit /b 1
        )
    ) else (
        echo [INFO] No tarball found at %TARBALL%. Falling back to system PATH for Python...
        for /f "tokens=*" %%i in ('where python 2^>nul') do (
            if not defined PYTHON_EXE set "PYTHON_EXE=%%i"
        )
    )
) else (
    echo [1/4] Packed environment already extracted at %ENV_DIR%.
)

if not exist "%PYTHON_EXE%" (
    echo [ERROR] No Python runtime found in %ENV_DIR% or system PATH.
    echo Please verify that environment\specguard-conda.tar.gz exists.
    pause
    exit /b 1
)

REM Execute conda-unpack for prefix relocation (Rule 01 Section 3, Rule 02 Section 3)
if exist "%ENV_DIR%\python.exe" (
    if not exist "%UNPACK_MARKER%" (
        echo [INFO] Running prefix relocation with conda-unpack...
        if exist "%UNPACK_EXE%" (
            call "%UNPACK_EXE%"
            if errorlevel 1 (
                echo [ERROR] conda-unpack failed to rewrite prefixes.
                pause
                exit /b 1
            )
            echo Relocation complete > "%UNPACK_MARKER%"
            echo [OK] Relocation completed successfully.
        ) else (
            echo [WARN] conda-unpack not found. Assuming environment is already relocated.
            echo Relocation skipped > "%UNPACK_MARKER%"
        )
    )
)

REM [2/4] Configure Runtime Environment Variables (Rule 01 Section 5)
if exist "%ENV_DIR%\python.exe" (
    set "PYTHONHOME=%ENV_DIR%"
    set "PATH=%ENV_DIR%;%ENV_DIR%\Library\bin;%ENV_DIR%\Library\mingw-w64\bin;%ENV_DIR%\Library\usr\bin;%ENV_DIR%\Scripts;%ENV_DIR%\bin;%PATH%"
)
set "PYTHONPATH=%APP_DIR%"
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
set "SPECGUARD_APP_DIR=%APP_DIR%"
set "SPECGUARD_DATA_DIR=%DATA_DIR%"
set "SPECGUARD_HOST=0.0.0.0"
set "SPECGUARD_PORT=8765"

REM [3/4] Ensure Persistent Data Storage (Rule 01 Section 4)
if not exist "%DATA_DIR%\database" mkdir "%DATA_DIR%\database" 2>nul
if not exist "%DATA_DIR%\uploads" mkdir "%DATA_DIR%\uploads" 2>nul
if not exist "%DATA_DIR%\reports" mkdir "%DATA_DIR%\reports" 2>nul
if not exist "%DATA_DIR%\logs" mkdir "%DATA_DIR%\logs" 2>nul
if not exist "%DATA_DIR%\repository" mkdir "%DATA_DIR%\repository" 2>nul

REM [4/4] In-situ Pre-Flight Verification Probe (Rule 06 Tier 1)
if exist "%SCRIPT_DIR%verify_environment.py" (
    echo [INFO] Running in-situ pre-flight verification probe...
    "%PYTHON_EXE%" "%SCRIPT_DIR%verify_environment.py"
    if errorlevel 1 (
        echo [ERROR] verify_environment.py failed. Refusing to boot broken environment.
        pause
        exit /b 1
    )
)

echo ==============================================================================
echo [INFO] Runtime Environment:  %ENV_DIR%
echo [INFO] Starting 100%% Offline Web Server...
echo [INFO] Local Web UI:         http://localhost:8765
echo [INFO] LAN Access:           http://0.0.0.0:8765 (use host LAN IP)
echo [INFO] Press Ctrl+C or run STOP_SPECguard.bat to stop the server.
echo ==============================================================================

cd /d "%APP_DIR%"
"%PYTHON_EXE%" app.py --host 0.0.0.0 --port 8765
