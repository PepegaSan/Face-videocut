@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found on PATH.
  pause
  exit /b 1
)

echo Creating .venv in this folder ^(optional isolated environment^)...
python -m venv .venv
if errorlevel 1 (
  echo Failed to create venv.
  pause
  exit /b 1
)

call "%~dp0.venv\Scripts\activate.bat"
python -m pip install --upgrade pip
python -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
  echo pip install failed.
  pause
  exit /b 1
)

python "%~dp0check_dependencies.py"
echo.
echo Done. Run:  call .venv\Scripts\activate.bat ^&^& python app.py
pause
