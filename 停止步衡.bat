@echo off
chcp 65001 >nul
set "PORT=8766"
if not "%~1"=="" set "PORT=%~1"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1
echo [buheng] stopped (port %PORT%).
ping -n 2 127.0.0.1 >nul
exit /b 0
