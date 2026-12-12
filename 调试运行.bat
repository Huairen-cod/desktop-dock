@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   Desktop Dock - console / troubleshooting
echo ============================================
py -3.12 desktop_dock.py
if errorlevel 1 (
  echo.
  echo [!] Python 3.12 launcher failed, trying default python...
  python desktop_dock.py
)
if errorlevel 1 (
  echo.
  echo [x] Failed to start. Make sure Python 3.12 (with tkinter) and Pillow are installed.
  pause
)
