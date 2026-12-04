@echo off
cd /d "%~dp0"
py -3 windows_usb.py %*
if errorlevel 1 pause
