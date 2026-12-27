@echo off
rem Installs what the window of JARVIS needs, and opens it; the rest is done there.
rem With --console everything is done in this terminal. It can be run again at any time.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
if errorlevel 1 if not defined JARVIS_NO_PAUSE pause
