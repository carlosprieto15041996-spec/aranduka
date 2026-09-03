@echo off
chcp 65001 >nul
title Aranduka - apagar
cd /d "%~dp0"
echo   Apagando el servidor local de Aranduka...
docker compose down
echo.
echo   Listo. Los datos quedan guardados (en Neon si configuraste .env,
echo   o en el volumen local si no).
echo.
pause
