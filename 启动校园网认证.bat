@echo off
setlocal
cd /d "%~dp0"

set "PYW="
if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if defined PYW goto :launch

for /f "delims=" %%I in ('where pythonw.exe 2^>nul') do (
    set "PYW=%%I"
    goto :launch
)
goto :missing

:launch
start "" "%PYW%" "%~dp0app.py"
exit /b 0

:missing
echo [ERROR] pythonw.exe not found.
echo Install Python, or run the dependency installer.
pause
exit /b 1
