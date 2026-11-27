@echo off
rem Install Python dependencies for Batch Archive Toolbox. ASCII only, CRLF.
cd /d "%~dp0"
set PY=
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    echo [ERROR] Python not found. Install Python 3.10+ first.
    echo Download: https://www.python.org/downloads/
    pause
    exit /b 1
)
%PY% -m pip install -r "%~dp0requirements.txt"
echo.
echo Done. Run launcher.bat to start.
pause