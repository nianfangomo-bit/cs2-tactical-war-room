@echo off
chcp 65001 >nul
cd /d "%~dp0"
title CS2 战术复盘台 (CS2 Tactical War Room)

echo ==================================================
echo   CS2 战术复盘台 · 本地启动引导
echo ==================================================

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python 3.10+ 并勾选 "Add Python to PATH"。
    echo 下载地址: https://www.python.org/downloads/
    pause
    exit /b 1
)

python -c "import demoparser2, pandas, PIL, imageio_ffmpeg" >nul 2>nul
if errorlevel 1 (
    echo [提示] 首次运行检测到缺少依赖，正在自动安装 requirements.txt ...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [错误] 依赖安装失败，请尝试切换镜像源后手动运行：
        echo        pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
        pause
        exit /b 1
    )
)

echo [就绪] 正在启动本地工作台服务 (http://127.0.0.1:18765) ...
start "" "http://127.0.0.1:18765"
python server\app.py
pause
