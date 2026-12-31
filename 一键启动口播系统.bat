@echo off
chcp 65001 >nul
title KB 全自动智能口播系统 · 老王讲AI · AI实战圈
setlocal EnableDelayedExpansion

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
cd /d "%ROOT_DIR%"

set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PATH=%ROOT_DIR%\env;%ROOT_DIR%\env\Scripts;%ROOT_DIR%\env\Library\bin;%ROOT_DIR%\env\Lib\site-packages\torch\lib;%ROOT_DIR%\env\ffmpeg\bin;%ROOT_DIR%\env\node;%PATH%"
set "PY_EXE=%ROOT_DIR%\env\python.exe"

if not exist "%PY_EXE%" (
    set "PY_EXE=%ROOT_DIR%\env\Scripts\python.exe"
)

if not exist "%PY_EXE%" (
    echo [错误] 未找到内置便携运行环境: "%ROOT_DIR%\env\python.exe"
    echo 请确认离线整合包已完整解压，且未放在临时压缩包预览窗口中直接运行！
    pause
    exit /b 1
)

"%PY_EXE%" "%ROOT_DIR%\scripts\windows_local_launcher.py" start %*
if errorlevel 1 (
    echo.
    echo [提示] 启动过程中遇到错误，请查看上方提示或 runtime\logs 目录下的日志。
    pause
)
