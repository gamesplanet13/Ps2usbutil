@echo off
cd /d "%~dp0"
py -3 manage_access_keys.py %*
if errorlevel 1 pause
