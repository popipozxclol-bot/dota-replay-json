@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if "%~1"=="" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app.py"
) else (
    "%~dp0.venv\Scripts\python.exe" "%~dp0app.py" %*
)

pause
