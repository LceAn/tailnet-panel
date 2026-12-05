@echo off
rem Double-click launcher for a source checkout (no install needed).
cd /d "%~dp0"
python -m tailnet_panel %*
if errorlevel 1 (
  echo.
  echo Startup failed. Check that Python 3.9+ and Tailscale are installed.
  pause
)
