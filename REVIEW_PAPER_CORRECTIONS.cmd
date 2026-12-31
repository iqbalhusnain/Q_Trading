@echo off
setlocal
cd /d "%~dp0" || goto fail
set "PY=%USERPROFILE%\.qtrading\venv-3f\Scripts\python.exe"
if not exist "%PY%" (
    echo Installed paper environment missing. Check INSTALL.cmd.
    goto fail
)
"%PY%" -u validation\operator_review.py || goto fail
pause
exit /b 0
:fail
echo Review interrupted. Do not promote data. Reopen to verify saved receipts.
pause
exit /b 1
