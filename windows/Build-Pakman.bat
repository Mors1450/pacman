@echo off
rem Double-click to build dist\Pakman-Setup.exe (takes a few minutes the first time).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1"
if errorlevel 1 (echo. & echo BUILD FAILED - the message above says why. & pause & exit /b 1)
echo. & echo Built dist\Pakman-Setup.exe & pause
