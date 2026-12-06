@echo off
chcp 65001 >nul
title JARVIS
cd /d "%~dp0"
rem Spusti Jarvise s cernym oknem, kde jsou videt pripadne chyby (pro reseni problemu).
".venv\Scripts\python.exe" main.py --mode voice
echo.
echo Jarvis skoncil. Okno muzes zavrit.
pause >nul
