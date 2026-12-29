@echo off
setlocal
cd /d "%~dp0"
set "V=%USERPROFILE%\.qtrading\venv-3f"
set "P=%V%\Scripts\python.exe"
if not exist "%P%" (
    echo Run INSTALL.cmd first.
    goto fail
)
"%P%" scripts\paper_app.py --command shutdown || goto fail
if not defined Q_PAPER_TEST pause
exit /b 0
:fail
echo Check that only one console is running on port 8765. Backup needs an initialized paper account.
echo See "%USERPROFILE%\.qtrading\paper-console\console.log"
if not defined Q_PAPER_TEST pause
exit /b 1
