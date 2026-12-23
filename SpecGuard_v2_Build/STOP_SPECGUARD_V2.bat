@echo off
setlocal
echo Stopping SpecGuard v2 on port 8765...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8765 " ^| findstr "LISTENING"') do (
    echo Terminating PID %%a
    taskkill /F /PID %%a >nul 2>&1
)
echo Done.
endlocal
