@echo off
setlocal
cd /d "%~dp0"

echo ============================================================
echo   Open Bosch ME7.3.1 — OBD-II KWP2000 Recon Tool (Read-Only)
echo   Alfa Romeo 156 GTA (3.2 V6 Busso) / Alfa / Fiat ME7.3.1
echo ============================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [FOUT] Python 3.10+ niet gevonden in PATH.
    echo Installeer Python via https://www.python.org/downloads/ (vink "Add Python to PATH" aan).
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Virtuele omgeving (.venv) aanmaken en dependencies installeren...
    python -m venv .venv
    if errorlevel 1 (
        echo [FOUT] Kon .venv niet aanmaken.
        pause
        exit /b 1
    )
    .\.venv\Scripts\python.exe -m pip install --upgrade pip >nul
    .\.venv\Scripts\python.exe -m pip install -e .
    if errorlevel 1 (
        echo [FOUT] Installatie mislukt.
        pause
        exit /b 1
    )
)

echo [2/2] Start ME7.3.1 OBD-II Recon (contact op MAR, motor UIT)...
echo.
.\.venv\Scripts\openme731.exe recon %*

echo.
echo Klaar! Stuur het aangemaakte recon_me731_*.json bestand terug voor analyse.
pause
