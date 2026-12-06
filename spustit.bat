@echo off
rem Spusti Jarvise s oknem HUD. Kdyz nefunguje, spust spustit_s_konzoli.bat - ukaze chybu.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Jarvis jeste neni nainstalovany. Nejdriv spust instalovat.bat.
    pause
    exit /b 1
)
rem Bez klice se po spusteni samo otevre okno Nastaveni.
start "" ".venv\Scripts\pythonw.exe" main.py --mode voice
