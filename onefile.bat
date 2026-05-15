@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\activate.bat" (
  call "%~dp0.venv\Scripts\activate.bat"
) else (
  where python >nul 2>nul
  if errorlevel 1 (
    echo No Python on PATH and no .venv — install Python or run install_venv.bat
    pause
    exit /b 1
  )
)

python -m pip show pyinstaller >nul 2>nul
if errorlevel 1 python -m pip install pyinstaller

python -m PyInstaller --clean --noconfirm "%~dp0Videocut.spec"
if errorlevel 1 (
  echo PyInstaller failed.
  pause
  exit /b 1
)

echo Output: dist\FaceSceneCut.exe
pause
