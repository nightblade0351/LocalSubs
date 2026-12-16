@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   打包 LocalSubs 为 exe（PyInstaller）
echo ============================================

rem 先把运行时数据复制一份出来，避免重新打包把任务记录清掉
if exist "dist\LocalSubs\data" (
  echo 备份 data 目录...
  if exist "_data_backup" rd /s /q "_data_backup"
  robocopy "dist\LocalSubs\data" "_data_backup" /E /NFL /NDL /NJH /NJS /NC /NS >nul
)

pyinstaller --noconfirm --windowed --name LocalSubs ^
  --icon "assets\icon.ico" ^
  --add-data "ui;ui" ^
  --add-data "assets\icon.ico;assets" ^
  --collect-data webview ^
  --collect-data faster_whisper ^
  --hidden-import webview.platforms.edgechromium ^
  --hidden-import clr ^
  --hidden-import pythonnet ^
  --exclude-module torch ^
  --exclude-module torchvision ^
  --exclude-module torchaudio ^
  --exclude-module tensorflow ^
  --exclude-module sympy ^
  --exclude-module matplotlib ^
  --exclude-module pandas ^
  app.py

rem 有 cuda 目录（CUDA 运行库）就复制到产物旁边，这样别的机器只要有驱动就能用 GPU
if exist "cuda\*.dll" (
  echo 复制 CUDA 运行库到 dist\LocalSubs\cuda ...
  robocopy "cuda" "dist\LocalSubs\cuda" /E /NFL /NDL /NJH /NJS /NC /NS >nul
)

rem 打包完成后还原数据
if exist "_data_backup" (
  echo 还原 data 目录...
  if not exist "dist\LocalSubs\data" mkdir "dist\LocalSubs\data"
  robocopy "_data_backup" "dist\LocalSubs\data" /E /NFL /NDL /NJH /NJS /NC /NS >nul
  rd /s /q "_data_backup"
)

echo.
echo 输出目录：dist\LocalSubs\
pause