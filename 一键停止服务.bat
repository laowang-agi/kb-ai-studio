@echo off
chcp 65001 >nul
title 停止 KB 全自动智能口播系统
setlocal

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
cd /d "%ROOT_DIR%"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PY_EXE=%ROOT_DIR%\env\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

"%PY_EXE%" "%ROOT_DIR%\scripts\windows_local_launcher.py" stop
ping 127.0.0.1 -n 2 >nul 2>&1
