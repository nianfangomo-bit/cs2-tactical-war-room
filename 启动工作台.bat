@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 CS2 手枪局战术与路线复盘工作台...
start "" "http://127.0.0.1:18765"
python server\app.py
pause
