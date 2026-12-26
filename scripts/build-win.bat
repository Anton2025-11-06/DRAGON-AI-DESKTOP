@echo off
chcp 65001 >nul 2>nul
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem Prefer system Python, otherwise use the bundled portable Python.
where python >nul 2>nul
if %errorlevel%==0 (
    set "PY=python"
) else (
    set "PY=%CD%\resources\runtime\python\python.exe"
)

echo.
echo   DRAGON-AI Desktop - Windows installer build
echo   Args  : %*
echo   Python: %PY%
echo(

"%PY%" "%CD%\scripts\build_win.py" %*
if errorlevel 1 (
    echo.
    echo   [FAILED] See latest log in .cache\build-logs
    echo.
    if "%~1"=="" pause
    exit /b 1
)

echo.
echo   [OK] Installer is in dist\
echo.
if "%~1"=="" pause
exit /b 0
