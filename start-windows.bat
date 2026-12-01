@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo 没有找到 Python，请先安装 Python 3，并在安装时勾选 Add Python to PATH。
  pause
  exit /b 1
)
python server.py --port 8899 %*
pause
