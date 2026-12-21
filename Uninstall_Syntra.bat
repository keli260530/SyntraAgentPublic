@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "LC_ALL=C.UTF-8"
set "LANG=C.UTF-8"
title Uninstall Syntra Agent

REM Installed build: run Uninstall.exe directly.
if exist "%~dp0Uninstall.exe" if exist "%~dp0runtime\Syntra.exe" (
    start "" "%~dp0Uninstall.exe" %*
    exit /b 0
)

REM Portable build with prebuilt uninstaller EXE.
if exist "%~dp0Uninstall_Syntra.exe" (
    start "" "%~dp0Uninstall_Syntra.exe" %*
    exit /b 0
)

REM Source build fallback: compile SyntraUninstaller.cs into TEMP using built-in csc.exe.
set "SRC=%~dp0installer\launcher\SyntraUninstaller.cs"
if not exist "%SRC%" (
    echo [ERROR] Missing uninstaller source: installer\launcher\SyntraUninstaller.cs
    pause
    exit /b 1
)
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not exist "%CSC%" (
    echo [ERROR] Built-in .NET Framework 4 compiler ^(csc.exe^) not found.
    pause
    exit /b 1
)
set "ICON="
if exist "%~dp0assets\syntra_icon.ico" set "ICON=/win32icon:%~dp0assets\syntra_icon.ico"
set "OUT=%TEMP%\SyntraUninstall_%RANDOM%%RANDOM%.exe"
echo Starting Syntra uninstaller...
if defined ICON (
    "%CSC%" /nologo /target:winexe /optimize+ /codepage:65001 "/out:%OUT%" "%ICON%" /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:Microsoft.CSharp.dll /r:System.Management.dll "%SRC%" >nul
) else (
    "%CSC%" /nologo /target:winexe /optimize+ /codepage:65001 "/out:%OUT%" /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:Microsoft.CSharp.dll /r:System.Management.dll "%SRC%" >nul
)
if errorlevel 1 (
    echo [ERROR] Failed to compile uninstaller executable.
    pause
    exit /b 1
)
cd /d "%TEMP%"
start "" "%OUT%" "/D=%~dp0." %*
exit /b 0
