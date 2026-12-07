@echo off
rem Build the standalone Control Board executable into dist/
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launchers\build.ps1" %*
if errorlevel 1 (echo. & echo ==^> FAILED - read the messages above.) else (echo. & echo ==^> Finished successfully.)
pause
