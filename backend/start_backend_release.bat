@echo off
chcp 65001 >nul
setlocal

set "SCRIPT_DIR=%~dp0"
set "PROJECT_ROOT=%SCRIPT_DIR%.."
set "VENV_PYTHON=%PROJECT_ROOT%\env\python.exe"
set "FRONTEND_DIST=%PROJECT_ROOT%\frontend-b\dist"
set "APP_URL=http://127.0.0.1:8777"
set "LOG_DIR=%SCRIPT_DIR%logs"
set "LOG_FILE=%LOG_DIR%\backend.log"

cd /d "%SCRIPT_DIR%"
set "APP_TASK_EXECUTION_MODE=direct"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>nul

set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"
set "PYTHONWARNINGS=ignore::SyntaxWarning"
set "NO_COLOR=1"
set "UVICORN_NO_COLOR=1"
set "APP_RELEASE_CONSOLE=1"
set "APP_SERVE_FRONTEND=1"
set "APP_FRONTEND_DIST=%FRONTEND_DIST%"

echo Backend service is starting...
echo App URL: %APP_URL%
echo Log file: %LOG_FILE%
echo Task progress will appear in this window.
echo.

if not exist "%FRONTEND_DIST%\index.html" (
  echo Frontend dist was not found.
  echo Please build frontend-b before release:
  echo   cd /d "%PROJECT_ROOT%\frontend-b"
  echo   npm run build
  pause
  exit /b 1
)

start "" powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command "$url='%APP_URL%'; for ($i=0; $i -lt 90; $i++) { try { $response = Invoke-WebRequest -UseBasicParsing -Uri ($url + '/health') -TimeoutSec 1; if ($response.StatusCode -ge 200) { Start-Process $url; break } } catch {} Start-Sleep -Seconds 1 }"

if exist "%VENV_PYTHON%" (
  "%VENV_PYTHON%" -m uvicorn app.main:app --host 127.0.0.1 --port 8777 --no-access-log --log-level warning --no-use-colors 2>&1 | "%VENV_PYTHON%" -m app.utils.release_log_filter
  goto :stopped
)

where python >nul 2>nul
if %errorlevel% equ 0 (
  echo Project python not found, fallback to system python.
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8777 --no-access-log --log-level warning --no-use-colors 2>&1 | python -m app.utils.release_log_filter
  goto :stopped
)

echo Python runtime was not found.
echo Expected: %VENV_PYTHON%
echo Or a python executable available in PATH.
pause
exit /b 1

:stopped
set "EXIT_CODE=%ERRORLEVEL%"
echo.
echo Backend service stopped. Exit code: %EXIT_CODE%
pause
exit /b %EXIT_CODE%

