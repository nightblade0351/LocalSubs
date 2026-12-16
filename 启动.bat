@echo off
chcp 65001 >nul
title LocalSubs 本地字幕
cd /d "%~dp0"

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  echo.
  echo [错误] 没有找到 Python。
  echo 请先安装 Python 3.9 或更高版本，安装时勾选 "Add Python to PATH"。
  echo 下载地址：https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)

echo ============================================
echo   LocalSubs - 纯本地字幕生成（无需登录）
echo   关闭本窗口即退出程序
echo ============================================
echo.

%PY% app.py

if errorlevel 1 (
  echo.
  echo [提示] 如果上面提示缺少模块，请执行：
  echo     pip install faster-whisper
  echo.
  pause
)