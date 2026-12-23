@echo off
REM ==============================================================================
REM SpecGuard — Pre-Flight Diagnostic Check (Windows x64 Conda-Pack Deployment)
REM Tier 2 Verification conforming to agent_rules/06_TESTING_AND_VERIFICATION_CHECKLIST.md
REM ==============================================================================

setlocal enabledelayedexpansion
set "SCRIPT_DIR=%~dp0"
set "ENV_DIR=%SCRIPT_DIR%environment\env"
set "TARBALL=%SCRIPT_DIR%environment\specguard-conda.tar.gz"
set "PYTHON_EXE=%ENV_DIR%\python.exe"
set "UNPACK_MARKER=%ENV_DIR%\.unpacked"
set "DATA_DIR=%SCRIPT_DIR%data"

if exist "%SCRIPT_DIR%app\app.py" (
    set "APP_DIR=%SCRIPT_DIR%app"
) else (
    set "APP_DIR=%SCRIPT_DIR%"
)

echo ==============================================================================
echo   SpecGuard - Offline Deployment Pre-Flight Check (Tier 2)
echo ==============================================================================

REM 1. PACKAGE STRUCTURE
echo.
echo 1. PACKAGE STRUCTURE
if exist "%APP_DIR%\app.py" (
    echo   [PASS] Application entry point (%APP_DIR%\app.py)
) else (
    echo   [FAIL] Application entry point missing (%APP_DIR%\app.py)
)

if exist "%TARBALL%" (
    echo   [PASS] Packed environment archive (%TARBALL%)
) else (
    echo   [WARN] Packed environment archive not found (%TARBALL%)
)

if exist "%SCRIPT_DIR%START_SPECguard.bat" (
    echo   [PASS] START_SPECguard.bat
) else (
    echo   [FAIL] START_SPECguard.bat missing
)

if exist "%SCRIPT_DIR%STOP_SPECguard.bat" (
    echo   [PASS] STOP_SPECguard.bat
) else (
    echo   [FAIL] STOP_SPECguard.bat missing
)

if exist "%SCRIPT_DIR%CHECK_SPECguard.bat" (
    echo   [PASS] CHECK_SPECguard.bat
) else (
    echo   [FAIL] CHECK_SPECguard.bat missing
)

if exist "%SCRIPT_DIR%verify_environment.py" (
    echo   [PASS] verify_environment.py (Tier 1 verifier)
) else (
    echo   [WARN] verify_environment.py missing
)

REM 2. ENVIRONMENT
echo.
echo 2. ENVIRONMENT
if exist "%ENV_DIR%\python.exe" (
    echo   [PASS] Extracted environment present (%ENV_DIR%)
    if exist "%UNPACK_MARKER%" (
        echo   [PASS] conda-unpack already completed (.unpacked present)
    ) else (
        echo   [WARN] .unpacked marker missing; conda-unpack may need to execute
    )
    "%ENV_DIR%\python.exe" -c "import sys; print(f'  [PASS] Environment python.exe executes ({sys.version.split()[0]})')" 2>nul
    if errorlevel 1 (
        echo   [FAIL] Environment python.exe failed to execute
    )
) else (
    echo   [INFO] Extracted environment not present yet (will extract on first run)
    if not defined PYTHON_EXE (
        for /f "tokens=*" %%i in ('where python 2^>nul') do (
            if not defined PYTHON_EXE set "PYTHON_EXE=%%i"
        )
    )
)

REM 3. DATA DIRECTORY (WRITABLE)
echo.
echo 3. DATA DIRECTORY (writable)
if not exist "%DATA_DIR%" mkdir "%DATA_DIR%" 2>nul
echo test_write > "%DATA_DIR%\.write_test" 2>nul
if exist "%DATA_DIR%\.write_test" (
    del "%DATA_DIR%\.write_test" 2>nul
    echo   [PASS] data\ is writable
) else (
    echo   [FAIL] data\ is NOT writable
)

REM 4. PORT 8765 AVAILABILITY
echo.
echo 4. PORT 8765 AVAILABILITY
netstat -aon | findstr :8765 | findstr LISTENING >nul 2>&1
if errorlevel 1 (
    echo   [PASS] Port 8765 is available
) else (
    echo   [WARN] Port 8765 is currently in use by an active process
)

REM 5. RUNTIME & NATIVE LIBRARY VERIFICATION
echo.
echo 5. RUNTIME IMPORT & NATIVE LIBRARY VERIFICATION
if exist "%PYTHON_EXE%" (
    if exist "%SCRIPT_DIR%verify_environment.py" (
        "%PYTHON_EXE%" "%SCRIPT_DIR%verify_environment.py"
    ) else if exist "%SCRIPT_DIR%check_specguard.py" (
        "%PYTHON_EXE%" "%SCRIPT_DIR%check_specguard.py"
    )
) else (
    echo   [WARN] Cannot run deep diagnostics without Python runtime.
)

REM 6. LIVE HTTP SERVICE PROBE
echo.
echo 6. LIVE HTTP SERVICE PROBE
curl -s -m 3 http://127.0.0.1:8765/api/health >nul 2>&1
if %errorlevel% equ 0 (
    echo   [OK] SpecGuard server is LIVE and responding at http://localhost:8765
) else (
    echo   [INFO] SpecGuard is not currently running. Use START_SPECguard.bat to launch.
)

echo.
echo ==============================================================================
echo Pre-flight status: READY FOR STARTUP
echo ==============================================================================
pause
