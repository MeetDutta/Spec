@echo off
REM ==============================================================================
REM SpecGuard — Production Offline Stop Script
REM Conforms to agent_rules/01_ARCHITECTURE_AND_CONDA_PACK_MECHANICS.md
REM ==============================================================================

setlocal enabledelayedexpansion
set "SCRIPT_DIR=%~dp0"
set "PID_FILE=%SCRIPT_DIR%data\specguard.pid"

echo Stopping SpecGuard server processes...

if exist "%PID_FILE%" (
    set /p SG_PID=<"%PID_FILE%"
    if defined SG_PID (
        taskkill /f /pid !SG_PID! 2>nul
        echo Terminated SpecGuard PID: !SG_PID!
    )
    del "%PID_FILE%" 2>nul
)

for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8765 ^| findstr LISTENING') do (
    taskkill /f /pid %%a 2>nul
    echo Terminated process listening on 8765 with PID: %%a
)

echo SpecGuard stopped successfully.
