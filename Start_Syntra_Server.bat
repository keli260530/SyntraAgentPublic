@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "LC_ALL=C.UTF-8"
set "LANG=C.UTF-8"
cd /d "%~dp0"

REM Syntra Headless Server Mode (local API, default 127.0.0.1:8765)
REM To listen on LAN, append: --host 0.0.0.0
set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY if exist "%~dp0runtime\python.exe" set "PY=%~dp0runtime\python.exe"
if not defined PY for /f "delims=" %%P in ('where python.exe 2^>nul') do (
    if not defined PY (
        echo %%P | findstr /I "WindowsApps" >nul
        if errorlevel 1 set "PY=%%P"
    )
)
if not defined PY set "PY=python"

"%PY%" "%~dp0syntra_headless.py" serve %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RC%
