@echo off
setlocal
cd /d "%~dp0"
title Gesture Control - console

rem ---- find Python: py launcher, python on PATH, then Anaconda ----
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY python --version >nul 2>nul && set "PY=python"
if not defined PY if exist "%USERPROFILE%\anaconda3\python.exe" set "PY=%USERPROFILE%\anaconda3\python.exe"
if not defined PY if exist "%USERPROFILE%\miniconda3\python.exe" set "PY=%USERPROFILE%\miniconda3\python.exe"
if not defined PY (
  echo Python not found. Install Python 3.12 from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during setup, then run this file again.
  goto :fail
)

rem ---- first run: create a private environment in .venv ----
if not exist ".venv\Scripts\python.exe" (
  echo First run: creating the environment, this takes a minute...
  %PY% -m venv .venv || goto :fail
)

rem ---- install or update libraries when requirements.txt changed ----
fc /b requirements.txt ".venv\requirements.installed" >nul 2>nul
if errorlevel 1 (
  echo Installing libraries ^(mediapipe, opencv, pycaw^)...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
  copy /y requirements.txt ".venv\requirements.installed" >nul
)

echo Starting Gesture Control...
".venv\Scripts\python.exe" main.py %*
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo Something went wrong. Read the message above, fix it and run run.bat again.
pause
exit /b 1
