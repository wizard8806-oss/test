@echo off
setlocal
chcp 65001 >nul
set "NoDefaultCurrentDirectoryInExePath=1"
title Oshsky - OPC and SCADA - Codex
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist "%PYTHON%" (
  "%PYTHON%" -I -B -X utf8 "%~dp0relay.py" station
) else (
  py.exe -3 -I -B -X utf8 "%~dp0relay.py" station
)
if errorlevel 1 pause
endlocal
