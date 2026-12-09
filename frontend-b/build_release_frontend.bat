@echo off
chcp 65001 >nul
setlocal

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"

where npm >nul 2>nul
if %errorlevel% neq 0 (
  echo npm was not found in PATH.
  echo Install Node.js on the development machine, then run this script again.
  pause
  exit /b 1
)

if not exist "node_modules" (
  echo frontend-b\node_modules was not found.
  echo Run npm install on the development machine before building.
  pause
  exit /b 1
)

echo Building frontend-b release files into frontend-b\dist...
call npm run build
if %errorlevel% neq 0 (
  echo Frontend-b build failed.
  pause
  exit /b %errorlevel%
)

echo.
echo Frontend-b release build is ready: %SCRIPT_DIR%dist
pause
