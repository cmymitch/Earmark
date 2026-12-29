@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Setting up Earmark for the first time. This takes a few minutes and only happens once.
  where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
  if not exist ".venv\Scripts\python.exe" (
    echo Could not find Python. Install Python 3.10 or newer from python.org, then run this again.
    pause
    exit /b 1
  )
)
fc /b requirements.txt ".venv\installed.txt" >nul 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Installing the dependencies failed. The messages above say why.
    pause
    exit /b 1
  )
  copy /y requirements.txt ".venv\installed.txt" >nul
)
start "" ".venv\Scripts\pythonw.exe" -m earmark %*
