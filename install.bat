@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found on PATH. Install Python 3.10+ and ensure "python" is on PATH, then retry.
  pause
  exit /b 1
)

echo === Python on PATH ===
where python
python --version
echo.

python "%~dp0check_dependencies.py"
set CHECK=%ERRORLEVEL%

if %CHECK% equ 0 (
  echo.
  echo Nothing to install — environment is ready.
  goto :done
)

echo.
echo Installing dependencies into this Python ^(same interpreter as above^)...
python -m pip install --upgrade pip
if errorlevel 1 (
  echo pip upgrade failed.
  pause
  exit /b 1
)
python -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
  echo pip install failed.
  pause
  exit /b 1
)

echo.
echo Verifying again...
python "%~dp0check_dependencies.py"
if errorlevel 1 (
  echo Verification still failed — check errors above.
  pause
  exit /b 1
)

:done
echo.
echo Run the app:  python app.py
echo Optional venv: see install_venv.bat
echo.
pause
