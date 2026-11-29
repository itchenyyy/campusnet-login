@echo off
setlocal
cd /d "%~dp0"

echo ========================================
echo   CampusNet Login - Install dependencies
echo ========================================
echo.

where python >nul 2>nul
if errorlevel 1 goto :nopython

python -c "import sys; print('Python', sys.version.split()[0])"
if errorlevel 1 goto :failed

echo.
echo Installing requests and playwright...
python -m pip install -r requirements.txt
if errorlevel 1 goto :failed

echo.
echo Checking Playwright...
python -c "import playwright; print('Playwright is installed')"
if errorlevel 1 goto :failed

echo.
echo [OK] Dependencies installed.
echo This app uses Microsoft Edge when available.
echo If Edge is missing, run:
echo     python -m playwright install chromium
echo.
pause
exit /b 0

:nopython
echo [ERROR] Python was not found.
echo Install Python 3.10+ and enable "Add python.exe to PATH".
echo Download: https://www.python.org/downloads/windows/
pause
exit /b 1

:failed
echo.
echo [ERROR] Dependency installation failed. Check your network and retry.
pause
exit /b 1
