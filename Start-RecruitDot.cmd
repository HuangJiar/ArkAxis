@echo off
setlocal
set "recruit_dot_python=%~dp0.venv\Scripts\python.exe"
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    fc /b "%~dp0requirements.txt" "%~dp0.venv\installed-requirements.txt" >nul 2>&1
    if not errorlevel 1 goto launch
)
pushd "%~dp0"
if not exist "%recruit_dot_python%" (
    python -m venv .venv
    if errorlevel 1 goto failed
)
"%recruit_dot_python%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
copy /y requirements.txt .venv\installed-requirements.txt >nul
popd
:launch
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py" %*
exit /b 0
:failed
popd
echo Setup failed. Check your 64-bit Python installation, pip and network connection.
pause
exit /b 1
