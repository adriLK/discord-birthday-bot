@echo off
setlocal
title Discord Birthday Bot

rem Work from this file's folder, wherever it was started from.
cd /d "%~dp0" || (pause & exit /b 1)

if not exist ".venv\Scripts\python.exe" (
    echo The virtual environment is missing. Open a terminal in this folder and run:
    echo.
    echo     py -3.14 -m venv .venv
    echo     .venv\Scripts\python.exe -m pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

echo Starting the bot. Press Ctrl+C to stop it.
".venv\Scripts\python.exe" bot.py
set "code=%errorlevel%"

rem This code means Ctrl+C was pressed during startup, which is not an error.
if "%code%"=="-1073741510" exit /b 0

rem Keep the window open after an error so the message can be read.
if not "%code%"=="0" (
    echo.
    echo The bot stopped with an error. See the message above.
    pause
)
exit /b %code%
