@echo off
setlocal
cd /d "%~dp0"

set "PYTHONPATH=%~dp0vendor"
set "HF_HOME=%~dp0.cache\hf"
set "HF_HUB_DISABLE_SYMLINKS_WARNING=1"

set "PYEXE=C:\Users\USER\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"

set "PORT=8020"

echo ============================================
echo   ClipForge - AI video clipping (local)
echo   On this PC:  http://127.0.0.1:%PORT%
echo   On your phone (same WiFi): http://172.20.10.10:%PORT%
echo   Keep this window open. Press Ctrl+C to stop.
echo ============================================

start "" /b cmd /c "timeout /t 4 /nobreak >nul && start http://127.0.0.1:%PORT%"

"%PYEXE%" -m uvicorn backend.main:app --host 0.0.0.0 --port %PORT%

echo.
echo Server stopped.
pause
