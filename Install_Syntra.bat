@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "LC_ALL=C.UTF-8"
set "LANG=C.UTF-8"
title Syntra Agent - One-Click Installer (MIT License)
cd /d "%~dp0"

echo ==============================================================
echo   Syntra Agent - One-Click Setup ^& Launcher (MIT License)
echo ==============================================================
echo.

REM 1. Prefer bundled standalone runtime (runtime\Syntra.exe + Syntra.exe)
if exist "%~dp0runtime\Syntra.exe" if exist "%~dp0Syntra.exe" (
    echo [OK] Bundled runtime detected. Creating shortcut and launching Syntra...
    if exist "%~dp0runtime\python.exe" if exist "%~dp0scripts\setup_startup_and_shortcut.py" (
        "%~dp0runtime\python.exe" "%~dp0scripts\setup_startup_and_shortcut.py" --silent --no-autostart >nul 2>&1
    )
    start "" "%~dp0Syntra.exe"
    exit /b 0
)

REM 2. Detect Python 3.9+ (PATH / py launcher / LOCALAPPDATA / Program Files)
set "PY_CMD="
set "PY_ARGS="
call :find_python
if not defined PY_CMD (
    echo [1/4] Python 3.9+ not found. Attempting to install Python 3.11 via winget...
    where winget >nul 2>&1
    if !errorlevel!==0 (
        winget install -e --id Python.Python.3.11 --scope user --accept-package-agreements --accept-source-agreements
        set "PATH=%LOCALAPPDATA%\Programs\Python\Python311;%LOCALAPPDATA%\Programs\Python\Python311\Scripts;%PATH%"
        call :find_python
        if defined PY_CMD (echo Python.Python.3.11)>"%~dp0.syntra_installed_python"
    )
)

if not defined PY_CMD (
    echo.
    echo [ERROR] Python 3.9 or later was not found and could not be installed automatically.
    echo Please install Python 3.11+ from https://www.python.org/downloads/
    echo ^(check "Add Python to PATH" during setup^), then run Install_Syntra.bat again.
    echo.
    pause
    exit /b 2
)

echo [1/4] Using Python: %PY_CMD% %PY_ARGS%

REM 3. Create isolated virtual environment (.venv)
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "VENV_PYW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%VENV_PY%" (
    echo [2/4] Creating isolated virtual environment ^(.venv^)...
    "%PY_CMD%" %PY_ARGS% -m venv "%~dp0.venv"
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv. Please check disk space and write permissions.
        pause
        exit /b 3
    )
) else (
    echo [2/4] Existing virtual environment ^(.venv^) detected. Skipping creation.
)

REM 4. Install required dependencies
echo [3/4] Installing dependencies ^(first run may take 1-3 minutes^)...
"%VENV_PY%" -m pip install --upgrade pip --quiet >nul 2>&1
"%VENV_PY%" -m installer --recommended --yes
if errorlevel 1 (
    echo [INFO] Falling back to requirements.txt installation...
    "%VENV_PY%" -m pip install -r "%~dp0requirements.txt"
    if errorlevel 1 (
        echo [ERROR] Dependency installation failed. Please check your internet connection.
        pause
        exit /b 4
    )
) else (
    "%VENV_PY%" -m pip install -r "%~dp0requirements.txt" --quiet
)

REM 5. Create desktop and Start Menu shortcuts
echo [4/4] Creating desktop and Start Menu shortcuts...
if exist "%~dp0scripts\setup_startup_and_shortcut.py" (
    "%VENV_PY%" "%~dp0scripts\setup_startup_and_shortcut.py" --no-autostart >nul 2>&1
)

REM 6. Register in Windows Settings -> Apps (Uninstall entry)
for %%I in ("%~dp0.") do set "PROJ=%%~fI"
set "UNREG=HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\Syntra.Source"
set "UNINST_TARGET=%PROJ%\Uninstall_Syntra.bat"
if exist "%~dp0Uninstall_Syntra.exe" set "UNINST_TARGET=%PROJ%\Uninstall_Syntra.exe"
reg add "%UNREG%" /v DisplayName /t REG_SZ /d "Syntra Agent (Source Install)" /f >nul 2>&1
reg add "%UNREG%" /v Publisher /t REG_SZ /d "Syntra Contributors (MIT)" /f >nul 2>&1
reg add "%UNREG%" /v InstallLocation /t REG_SZ /d "%PROJ%" /f >nul 2>&1
reg add "%UNREG%" /v DisplayIcon /t REG_SZ /d "%PROJ%\assets\syntra_icon.ico" /f >nul 2>&1
reg add "%UNREG%" /v UninstallString /t REG_SZ /d "\"%UNINST_TARGET%\"" /f >nul 2>&1
reg add "%UNREG%" /v NoModify /t REG_DWORD /d 1 /f >nul 2>&1
reg add "%UNREG%" /v NoRepair /t REG_DWORD /d 1 /f >nul 2>&1

echo.
echo ==============================================================
echo   Installation complete! Launching Syntra...
echo   To remove later: Windows Settings -^> Apps or run Uninstall_Syntra.exe
echo ==============================================================
if exist "%VENV_PYW%" (
    start "" "%VENV_PYW%" "%~dp0desktop_app.py"
) else (
    start "" "%VENV_PY%" "%~dp0desktop_app.py"
)
exit /b 0

:find_python
for %%C in (python python3) do (
    if not defined PY_CMD (
        for /f "delims=" %%P in ('where %%C 2^>nul') do (
            if not defined PY_CMD (
                echo %%P | findstr /I "WindowsApps" >nul
                if errorlevel 1 (
                    "%%P" -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
                    if !errorlevel!==0 (
                        set "PY_CMD=%%P"
                        set "PY_ARGS="
                    )
                )
            )
        )
    )
)
if not defined PY_CMD (
    where py >nul 2>&1
    if !errorlevel!==0 (
        py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
        if !errorlevel!==0 (
            set "PY_CMD=py"
            set "PY_ARGS=-3"
        )
    )
)
if not defined PY_CMD (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
        if not defined PY_CMD if exist "%%~fD\python.exe" (
            "%%~fD\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
            if !errorlevel!==0 (
                set "PY_CMD=%%~fD\python.exe"
                set "PY_ARGS="
            )
        )
    )
)
if not defined PY_CMD (
    for /d %%D in ("%ProgramFiles%\Python3*") do (
        if not defined PY_CMD if exist "%%~fD\python.exe" (
            "%%~fD\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
            if !errorlevel!==0 (
                set "PY_CMD=%%~fD\python.exe"
                set "PY_ARGS="
            )
        )
    )
)
exit /b 0
