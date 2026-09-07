@echo off
chcp 65001 >nul
title Aranduka - actualizar
cd /d "%~dp0"

where git >nul 2>nul
if errorlevel 1 goto singit

python -m scripts.local actualizar
ping -n 4 127.0.0.1 >nul
exit /b 0

:singit
echo.
echo   [ERROR] Falta Git.  Instalalo desde  https://git-scm.com/download/win
echo.
pause
exit /b 1
