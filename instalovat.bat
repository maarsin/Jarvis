@echo off
setlocal
title Instalace Jarvise
cd /d "%~dp0"
echo ============================================
echo   JARVIS - instalace
echo ============================================
echo.

rem ---------- 1) Python 3.12 ----------
set "PYEXE="
call :findpy
if defined PYEXE goto :havepy

echo Python 3.12 jsem nenasel.
echo Muzu ho nainstalovat automaticky (pres winget, asi 30 MB).
choice /c AN /m "Nainstalovat Python 3.12? (A = ano, N = ne)"
if errorlevel 2 goto :nopy
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
call :findpy
if defined PYEXE goto :havepy
echo.
echo Python se nepodarilo najit ani po instalaci.
echo Zavri toto okno a spust instalovat.bat znovu (nebo restartuj pocitac).
pause
exit /b 1

:nopy
echo.
echo Bez Pythonu 3.12 to nepujde. Stahni ho z https://www.python.org/downloads/
echo (pri instalaci zaskrtni "Add python.exe to PATH") a spust instalovat.bat znovu.
pause
exit /b 1

:havepy
echo Python: %PYEXE%
echo.

rem ---------- 2) Virtualni prostredi ----------
if exist ".venv\Scripts\python.exe" (
    echo Slozka .venv uz existuje - pouziju ji.
) else (
    echo Vytvarim virtualni prostredi .venv ...
    "%PYEXE%" -m venv .venv
    if errorlevel 1 (
        echo Nepodarilo se vytvorit .venv.
        pause
        exit /b 1
    )
)

rem ---------- 3) Balicky ----------
echo.
echo Instaluji balicky (muze trvat nekolik minut) ...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo Instalace balicku selhala. Zkontroluj internet a spust instalovat.bat znovu.
    pause
    exit /b 1
)

rem ---------- 4) Grafika NVIDIA (volitelne) ----------
where nvidia-smi >nul 2>&1
if errorlevel 1 goto :nogpu
echo.
echo Nasel jsem grafiku NVIDIA. Muzu doinstalovat knihovny CUDA (asi 1 GB),
echo aby rozpoznavani reci bylo rychlejsi a presnejsi.
choice /c AN /m "Doinstalovat CUDA knihovny? (A = ano, N = ne)"
if errorlevel 2 goto :nogpu
".venv\Scripts\python.exe" -m pip install -r requirements-gpu.txt
:nogpu

rem ---------- 5) Soubor s klici ----------
if not exist "data" mkdir data
if not exist ".env" copy ".env.example" ".env" >nul

rem ---------- 6) Zastupce na plose ----------
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Jarvis.lnk'); $s.TargetPath='%~dp0spustit.bat'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0jarvis.ico'; $s.WindowStyle=7; $s.Save()" >nul 2>&1

echo.
echo ============================================
echo   Hotovo!
echo ============================================
echo Ted se otevre Poznamkovy blok se souborem .env.
echo Za GEMINI_API_KEY= vloz svuj klic (viz NAVOD.txt), uloz (Ctrl+S) a zavri.
echo Pak spust Jarvise zastupcem "Jarvis" na plose nebo souborem spustit.bat.
echo.
pause
notepad ".env"
exit /b 0

rem ---------- hledani Pythonu 3.12 ----------
:findpy
for /f "delims=" %%i in ('py -3.12 -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
if defined PYEXE exit /b 0
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PYEXE exit /b 0
if exist "%ProgramFiles%\Python312\python.exe" set "PYEXE=%ProgramFiles%\Python312\python.exe"
exit /b 0
