@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo 未找到 Python。请先安装 Python 3.11 或更高版本，并在安装时勾选 Add Python to PATH。
  pause
  exit /b 1
)
echo 正在启动 mcpackup 整合包更新器...
python -m mcpackup web
if errorlevel 1 (
  echo.
  echo 启动失败，请检查上方错误信息。
  pause
)
