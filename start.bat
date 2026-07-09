@echo off
rem Statement Audit — one-click local launcher (Windows)
rem Starts the web server and opens the app in your default browser.
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python is required but was not found. Install it from https://python.org
    pause
    exit /b 1
)

echo Installing/checking dependencies (first run may take a minute)...
python -m pip install -q -r requirements.txt

echo.
echo Starting Statement Audit at http://localhost:8000
echo Keep this window open while using the app. Press Ctrl+C to stop.
echo.

start "" cmd /c "timeout /t 2 >nul & start http://localhost:8000"
python -m uvicorn server:app --host 127.0.0.1 --port 8000
