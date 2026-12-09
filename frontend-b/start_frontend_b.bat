@echo off
setlocal

set "SCRIPT_DIR=%~dp0"

cd /d "%SCRIPT_DIR%"

where npm >nul 2>nul
if %errorlevel% neq 0 (
  echo npm not found in PATH.
  echo Please install Node.js and make sure npm is available.
  pause
  goto :eof
)

echo Starting frontend-b development server at http://0.0.0.0:8666
echo This is for development only. Release package uses frontend-b\dist through backend.
call npm run dev -- --host 0.0.0.0 --port 8666
