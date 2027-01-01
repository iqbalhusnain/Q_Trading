@echo off
setlocal
cd /d "%~dp0" || goto fail
set "PY=%USERPROFILE%\.qtrading\venv-3f\Scripts\python.exe"
if not exist "%PY%" (
    echo Installed paper environment missing. Check INSTALL.cmd.
    goto fail
)
"%PY%" -u validation\group_review.py || goto fail
pause
exit /b 0
:fail
echo Review stopped. Reopen to check saved receipts. Do not delete the receipt store.
pause
exit /b 1
