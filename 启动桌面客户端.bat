@echo off
chcp 65001 >nul
title 启动 KB-口播系统 桌面客户端
setlocal

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"

if exist "%ROOT_DIR%\desktop-app\KB-口播系统.exe" (
    start "" "%ROOT_DIR%\desktop-app\KB-口播系统.exe"
    exit /b 0
)

if exist "%LOCALAPPDATA%\Programs\KB-口播系统\KB-口播系统.exe" (
    start "" "%LOCALAPPDATA%\Programs\KB-口播系统\KB-口播系统.exe"
    exit /b 0
)

if exist "%LOCALAPPDATA%\Programs\kb-ai-desktop\KB-口播系统.exe" (
    start "" "%LOCALAPPDATA%\Programs\kb-ai-desktop\KB-口播系统.exe"
    exit /b 0
)

for %%F in ("%ROOT_DIR%\downloads\desktop\update\KB-AI-Desktop-Setup-*.exe") do (
    echo [提示] 首次启动桌面客户端，正在运行内置离线安装包: %%~nxF
    echo 安装完成后会自动打开桌面客户端并默认连接本机 http://127.0.0.1:8777 ...
    start "" "%%~fF"
    exit /b 0
)

echo [提示] 请先运行「一键启动口播系统.bat」，然后在网页右上角点击「桌面版下载」。
pause
