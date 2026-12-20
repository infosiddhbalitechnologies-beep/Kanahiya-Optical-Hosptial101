@echo off
setlocal
cd /d "%~dp0"
title Kanhaiya Eye Care & Optical website

set PY=
where py >nul 2>nul && set PY=py
if "%PY%"=="" where python >nul 2>nul && set PY=python
if "%PY%"=="" goto nopython

if exist ".venv\Scripts\python.exe" goto havevenv
echo First run: setting things up. Please wait a minute...
%PY% -m venv .venv
if errorlevel 1 goto fail
:havevenv

".venv\Scripts\python.exe" -c "import flask" >nul 2>nul
if not errorlevel 1 goto run
echo Installing what the website needs. This needs internet, only the first time...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail

:run
".venv\Scripts\python.exe" app.py
echo.
echo The website has stopped.
pause
exit /b 0

:nopython
echo Python is not installed on this computer.
echo 1. Go to https://www.python.org/downloads/ and install Python.
echo 2. On the first install screen, tick the box "Add python.exe to PATH".
echo 3. Then double-click START_WINDOWS.bat again.
pause
exit /b 1

:fail
echo.
echo Something went wrong during setup. Check your internet connection and try again.
echo If it keeps failing, take a photo of this window and send it to your developer.
pause
exit /b 1
