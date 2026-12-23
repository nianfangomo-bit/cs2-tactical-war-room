@echo off
chcp 65001 >nul
cd /d "%~dp0"
title CS2 Tactical War Room

echo ==================================================
echo   CS2 Tactical War Room - Local Launcher
echo ==================================================

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.10+ not found. Please install Python and check "Add Python to PATH".
    echo Download: https://www.python.org/downloads/
    pause
    exit /b 1
)

python -c "import demoparser2, pandas, PIL, imageio_ffmpeg" >nul 2>nul
if errorlevel 1 (
    echo [SETUP] Installing dependencies from requirements.txt ...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies. Please run manually:
        echo         pip install -r requirements.txt
        pause
        exit /b 1
    )
)

echo [READY] Starting local workbench at http://127.0.0.1:18765 ...
start "" "http://127.0.0.1:18765"
python server\app.py
pause
