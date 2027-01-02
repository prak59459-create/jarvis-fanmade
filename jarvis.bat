@echo off
rem Opens the window of JARVIS. Everything else is done in this terminal:
rem jarvis.bat --console / mic / doctor / autostart / key / ipad / bench / compare
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\jarvisw.exe" (
    echo Please run setup.bat first.
    pause
    exit /b 1
)
set WINDOW=
if "%~1"=="" set WINDOW=1
if "%~1"=="--setup" set WINDOW=1
if "%~1"=="--standby" set WINDOW=1
if "%~1"=="--text" set WINDOW=1
if defined WINDOW (
    start "" ".venv\Scripts\jarvisw.exe" %*
    exit /b
)
".venv\Scripts\jarvis.exe" %*
if errorlevel 1 if not defined JARVIS_NO_PAUSE pause
