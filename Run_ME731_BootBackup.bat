@echo off
setlocal
cd /d "%~dp0"

echo ================================================================
echo  Open Bosch ME7.3.1 - Boot Mode Kluis-Backup (100%% Read-Only)
echo  Kabel: VAG KKL USB (FTDI)  ^|  Pin 20 (Stekker A) aan massa
echo ================================================================
echo.
echo Stappenplan voor in de auto of op de werkbank:
echo   1. Zet contact UIT (of 12V bench-voeding UIT).
echo   2. Verbind Connector A Pin 20 met GND (via 1-4.7 kOhm weerstand).
echo   3. Sluit de VAG KKL USB-kabel aan (NIET de OBDLink SX!).
echo   4. Zet contact op MAR (motor UIT, acculader aanbevolen).
echo.
echo Kies een actie:
echo   [1] Alleen Boot Mode testen (bsl-probe, 1 sec)
echo   [2] Alleen 1 KB EEPROM backup (ST95080, ~3 sec, 2x verificatie)
echo   [3] Volledige Kluis-Backup: EEPROM (1 KB) + Flash (512 KB, 2x)
echo   [4] Volledige Kluis-Backup op 19200 baud (extra stabiel)
echo   [5] Simulatie testen zonder auto
echo.
set /p CHOICE="Keuze (1-5): "

set PYTHONPATH=%~dp0src

if "%CHOICE%"=="1" (
    python -m openme731 bsl-probe --baud 9600
) else if "%CHOICE%"=="2" (
    python -m openme731 bsl-backup --target eeprom --baud 10400
) else if "%CHOICE%"=="3" (
    python -m openme731 bsl-backup --target both --baud 57600
) else if "%CHOICE%"=="4" (
    python -m openme731 bsl-backup --target both --baud 19200
) else if "%CHOICE%"=="5" (
    python -m openme731 bsl-backup --target both --simulate
) else (
    echo Ongeldige keuze.
)

echo.
pause
