@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto check
py -3.13 -m venv .venv
if errorlevel 1 (
  echo Install 64-bit Python 3.13 with the Python Launcher and Tk, then retry.
  pause
  exit /b 1
)
:check
".venv\Scripts\python.exe" -X utf8 -c "import tkinter,cv2,numpy,PIL.ImageTk,pc,wsproto" 2>nul
if not errorlevel 1 goto start
".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements.txt
if errorlevel 1 (
  echo Setup failed. Check network and Python installation.
  pause
  exit /b 1
)
:start
start "" "%~dp0.venv\Scripts\pythonw.exe" -X utf8 "%~dp0studio.py" %*
