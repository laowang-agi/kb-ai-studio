@echo off
setlocal

set "SCRIPT_DIR=%~dp0"
set "PROJECT_ROOT=%SCRIPT_DIR%.."
set "VENV_PYTHON=%PROJECT_ROOT%\env\python.exe"

cd /d "%SCRIPT_DIR%"
set "APP_TASK_EXECUTION_MODE=direct"

if exist "%VENV_PYTHON%" (
  echo Using project python: "%VENV_PYTHON%"
  "%VENV_PYTHON%" -m uvicorn app.main:app --host 0.0.0.0 --port 8777 --reload
  goto :eof
)

where python >nul 2>nul
if %errorlevel% equ 0 (
  echo Project python not found, fallback to system python.
  python -m uvicorn app.main:app --host 0.0.0.0 --port 8777 --reload
  goto :eof
)

echo Python not found. Expected:
echo   %VENV_PYTHON%
echo or a system python in PATH.
pause

