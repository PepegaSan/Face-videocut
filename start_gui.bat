@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\activate.bat" (
  call "%~dp0.venv\Scripts\activate.bat"
)

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found on PATH. Run install.bat or install_venv.bat first.
  pause
  exit /b 1
)

python "%~dp0app.py"
set EXITCODE=%ERRORLEVEL%
if %EXITCODE% neq 0 (
  echo.
  echo app.py exited with code %EXITCODE%.
  pause
)
exit /b %EXITCODE%
