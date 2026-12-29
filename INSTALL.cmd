@echo off
setlocal
cd /d "%~dp0"
set "V=%USERPROFILE%\.qtrading\venv-3f"
set "P=%V%\Scripts\python.exe"
if not exist "%P%" (
    py -3.13 -m venv "%V%" || goto fail
)
"%P%" -m pip install --disable-pip-version-check --only-binary=:all: -r requirements-paper.txt || goto fail
"%P%" -m pip check || goto fail
"%P%" -c "import sys;sys.path[:0]=['src','scripts'];import MetaTrader5,paper_app;assert sys.version_info[:2]==(3,13)" || goto fail
echo Installed. Double-click START_PAPER_TRADING.cmd
goto done
:fail
echo Install Python 3.13 x64 with the Windows launcher and check internet access.
if not defined Q_PAPER_TEST pause
exit /b 1
:done
if not defined Q_PAPER_TEST pause
