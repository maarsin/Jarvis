@echo off
rem Spusti Jarvise s oknem HUD. Kdyz nefunguje, spust spustit_s_konzoli.bat - ukaze chybu.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Jarvis jeste neni nainstalovany. Nejdriv spust instalovat.bat.
    pause
    exit /b 1
)
findstr /r /c:"^GEMINI_API_KEY=..*" /c:"^OPENAI_API_KEY=..*" ".env" >nul 2>&1
if errorlevel 1 (
    echo V souboru .env chybi API klic. Vloz klic za GEMINI_API_KEY= (viz NAVOD.txt^).
    pause
    notepad ".env"
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" main.py --mode voice
