@echo off
title BLASTWAVE SENDER v2.0
color 0A
echo.
echo  Checking Python...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo  [!] Python not found. Please install Python 3.8+ from python.org
    pause
    exit /b
)

echo  Checking dependencies...
pip install -q PySocks >nul 2>&1

echo  Starting BlastWave...
echo.
python blastwave.py
pause
