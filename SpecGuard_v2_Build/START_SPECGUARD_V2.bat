@echo off
setlocal
title SpecGuard v2 — Offline Engineering Verification Platform

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
cd /d "%APP_DIR%"

set "PYTHON_EXE=%APP_DIR%\environment\env\python.exe"
if not exist "%PYTHON_EXE%" (
    if exist "%APP_DIR%\SpecGuard-Offline-Conda\environment\env\python.exe" (
        set "PYTHON_EXE=%APP_DIR%\SpecGuard-Offline-Conda\environment\env\python.exe"
    )
)

if not exist "%PYTHON_EXE%" (
    echo [ERROR] Bundled Python 3.11 Conda-Pack runtime not found.
    echo Expected: %APP_DIR%\environment\env\python.exe
    echo Extract SpecGuard-Offline-Conda\environment\specguard-conda.tar.gz into environment\env first.
    pause
    exit /b 1
)

if not defined SPECGUARD_HOST set "SPECGUARD_HOST=127.0.0.1"
if not defined SPECGUARD_PORT set "SPECGUARD_PORT=8765"

if not exist "%APP_DIR%\data\logs" mkdir "%APP_DIR%\data\logs"

echo ==============================================================
echo  SpecGuard v2 (Offline Mode)
echo  Runtime : %PYTHON_EXE%
echo  Address : http://%SPECGUARD_HOST%:%SPECGUARD_PORT%
echo  Logs    : %APP_DIR%\data\logs\specguard_v2.jsonl
echo  Legacy  : data\specguard.db preserved untouched
echo ==============================================================

"%PYTHON_EXE%" app_v2.py
if errorlevel 1 (
    echo [ERROR] SpecGuard v2 exited with error code %errorlevel%.
    echo Inspect %APP_DIR%\data\logs\specguard_v2.jsonl for details.
    pause
    exit /b %errorlevel%
)
endlocal
