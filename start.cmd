@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    python -m venv .venv
    if errorlevel 1 goto fail
)
"%PY%" -c "import mcp, httpx, PIL.ImageTk" >nul 2>&1
if errorlevel 1 (
    "%PY%" -m pip install -r requirements.txt
    if errorlevel 1 goto fail
)
"%PY%" im.py gui
if not errorlevel 1 exit /b 0
:fail
echo Check Python 3.12, Tk and the network connection.
pause
exit /b 1
