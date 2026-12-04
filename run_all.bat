@echo off
rem -------------------------------------------------------------------
rem MediGuide - Flash Pico W (if connected) & Start Server + Listeners
rem -------------------------------------------------------------------
set PROJECT_ROOT=d:\Yehia\MediGuide
cd /d %PROJECT_ROOT%

echo [1/2] Checking if Raspberry Pi Pico W is connected over USB to auto-upload firmware...
python deploy_to_pico.py

echo [2/2] Starting MediGuide Caregiver Server + Pico W USB & Wi-Fi UDP Listener...
python web_server.py
