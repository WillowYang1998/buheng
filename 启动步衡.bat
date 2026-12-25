@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
set "PORT=8766"
if not "%~1"=="" set "PORT=%~1"

rem ---- 查找可用的 Python：优先 WorkBuddy 自带版本，其次系统 PATH 的 pythonw / pyw ----
set "PYW="
set "PYARGS="
for /d %%D in ("%USERPROFILE%\.workbuddy\binaries\python\versions\*") do (
  if not defined PYW if exist "%%~fD\pythonw.exe" set "PYW=%%~fD\pythonw.exe"
)
if not defined PYW (
  for /f "delims=" %%P in ('where pythonw.exe 2^>nul') do (
    if not defined PYW set "PYW=%%~P"
  )
)
if not defined PYW (
  for /f "delims=" %%P in ('where pyw.exe 2^>nul') do (
    if not defined PYW (
      set "PYW=%%~P"
      set "PYARGS=-3"
    )
  )
)
if not defined PYW (
  echo [buheng] 未找到 Python。请先安装 Python 3.10 或更高版本，或让 WorkBuddy 帮你检查环境。
  pause
  exit /b 1
)

netstat -ano | findstr ":%PORT% " | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 goto open

start "" "%PYW%" %PYARGS% -B "%ROOT%scripts\server.py" --port %PORT%

set /a n=0
:wait
netstat -ano | findstr ":%PORT% " | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 goto open
set /a n+=1
if %n% GEQ 25 goto failed
ping -n 2 127.0.0.1 >nul
goto wait

:open
start "" "http://127.0.0.1:%PORT%/"
exit /b 0

:failed
echo [buheng] 服务未能在 %PORT% 端口启动。
echo 可手动运行: "%PYW%" %PYARGS% -B "%ROOT%scripts\server.py" --port %PORT%
pause
exit /b 1
