@echo off
rem Batch Archive Toolbox launcher - no console window. ASCII only, CRLF line endings.
rem Why ASCII: a .bat containing non-ASCII bytes breaks cmd parsing when lines end with LF.
setlocal
cd /d "%~dp0"

set "PYW="
for /f "delims=" %%D in ('dir /b /a:d /o-d "%LOCALAPPDATA%\Python\pythoncore-*" 2^>nul') do (
    if not defined PYW if exist "%LOCALAPPDATA%\Python\%%D\pythonw.exe" set "PYW=%LOCALAPPDATA%\Python\%%D\pythonw.exe"
)
if not defined PYW for /f "delims=" %%P in ('where pythonw 2^>nul ^| findstr /i /v "WindowsApps"') do if not defined PYW set "PYW=%%P"

if not defined PYW (
    echo [ERROR] Python 3.10+ not found.
    echo Install Python and check "Add Python to PATH", then retry.
    echo Download: https://www.python.org/downloads/
    pause
    exit /b 1
)

start "" "%PYW%" "%~dp0main.pyw"
endlocal