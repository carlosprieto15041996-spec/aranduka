@echo off
chcp 65001 >nul
title Aranduka - actualizar a la última versión
cd /d "%~dp0"
echo   Bajando la última versión de Aranduka...
git pull
if errorlevel 1 (
  echo   [ERROR] No se pudo actualizar. Reviso si git está instalado y hay internet.
  pause
  exit /b 1
)
echo.
echo   Reconstruyendo y reiniciando...
docker compose up -d --build
echo.
echo   Listo. Versión actualizada.
timeout /t 2 >nul
curl -s http://localhost:8000/version
echo.
pause
