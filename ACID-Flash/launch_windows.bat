@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto run

where py >nul 2>nul
if errorlevel 1 (
  echo Python launcher was not found. Install Python 3.12 x64 from python.org.
  pause
  exit /b 1
)

echo Creating local environment in .venv ...
py -3.12 -m venv .venv
if errorlevel 1 (
  echo Python 3.12 was not found. Install Python 3.12 x64 from python.org.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed

:run
".venv\Scripts\python.exe" main.py
if errorlevel 1 pause
exit /b %ERRORLEVEL%

:failed
echo Dependency installation failed. Check your internet connection and try again.
pause
exit /b 1
