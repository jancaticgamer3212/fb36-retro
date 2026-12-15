@echo off
setlocal
cd /d "%~dp0"
set "PY=%~dp0tools\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0tools\build_all.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo BUILD FAILED (exit %RC%)
exit /b %RC%
