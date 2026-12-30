@echo off
setlocal
cd /d "%~dp0"
set "P=%USERPROFILE%\.qtrading\venv-3f\Scripts\python.exe"
if not exist "%P%" (
 echo Run INSTALL.cmd first.
 pause
 exit /b 1
)
"%P%" validation\analyze_rollover.py
set "result=%errorlevel%"
if "%result%"=="2" echo Incomplete evidence or exceptions. Review the report.
if "%result%"=="1" echo Analysis failed. Preserve the recording and check the error above.
if not defined Q_PAPER_TEST pause
exit /b %result%
