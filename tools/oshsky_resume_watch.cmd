@echo off
setlocal
chcp 65001 >nul
title Oshsky - passive monitor
set "NoDefaultCurrentDirectoryInExePath=1"
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PYTHON%" (
  echo Нужен установленный Python 3.13 этого профиля.
  pause
  exit /b 1
)
"%PYTHON%" -I -S -B -X utf8 "%~dp0oshsky_resume_watch.py"
pause
endlocal
