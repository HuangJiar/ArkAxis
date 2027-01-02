@echo off
setlocal
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    call "%~dp0Start-RecruitDot.cmd" --session
    exit /b
)
start "" "%~dp0.venv\Scripts\pythonw.exe" -I -B -X utf8 "%~dp0main.py" --session
