@echo off
setlocal
cd /d "%~dp0"
set "P=%USERPROFILE%\.qtrading\venv-3f\Scripts\python.exe"
if not exist "%P%" (
 echo Run INSTALL.cmd first.
 pause
 exit /b 1
)
echo Private read-only MT5 recorder. Leave this window open. Press Ctrl+C to stop.
"%P%" validation\rollover_3f4.py
pause
