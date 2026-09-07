@echo off
chcp 65001 >nul
title Aranduka
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 goto sinpython

python -m scripts.local arrancar
ping -n 6 127.0.0.1 >nul
exit /b 0

:sinpython
echo.
echo   [ERROR] No se encuentra Python en esta computadora.
echo.
echo   Instalalo desde   https://www.python.org/downloads/
echo   En el instalador, marca la casilla "Add python.exe to PATH".
echo.
pause
exit /b 1
