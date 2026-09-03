@echo off
chcp 65001 >nul
title Aranduka - servidor local
cd /d "%~dp0"

echo.
echo   ===  ARANDUKA  ===  arrancando el servidor local...
echo.

where docker >nul 2>nul
if errorlevel 1 (
  echo   [ERROR] No se encuentra Docker.
  echo   Instalá Docker Desktop desde https://www.docker.com/products/docker-desktop/
  echo   y volvé a abrir este archivo.
  echo.
  pause
  exit /b 1
)

docker info >nul 2>nul
if errorlevel 1 (
  echo   [ERROR] Docker Desktop no está corriendo. Abrilo y esperá a que diga "running",
  echo   despues volvé a abrir este archivo.
  echo.
  pause
  exit /b 1
)

if not exist ".env" (
  echo   [AVISO] No hay archivo .env  -  se va a usar una base SQLite local separada.
  echo   Para usar la misma base que producción: copiá  .env.ejemplo  como  .env
  echo   y pegá la connection string de Neon en DATABASE_URL.
  echo.
)

echo   Construyendo la imagen (la primera vez tarda unos minutos)...
docker compose up -d --build
if errorlevel 1 (
  echo.
  echo   [ERROR] No se pudo levantar el servidor. Mirá el mensaje de arriba.
  pause
  exit /b 1
)

echo.
echo   Esperando a que responda...
set /a intentos=0
:espera
set /a intentos+=1
curl -s -o nul -m 5 http://localhost:8000/version && goto listo
if %intentos% geq 30 goto lento
timeout /t 2 >nul
goto espera

:lento
echo   Está tardando más de lo normal. Reviso los logs:
docker compose logs --tail 30 aranduka
echo.
echo   Igual probá abrir  http://localhost:8000/ui/  en el navegador.
goto fin

:listo
echo.
echo   LISTO. Aranduka está corriendo.
echo.
echo   En esta computadora:      http://localhost:8000/ui/
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do (
  for /f "tokens=1" %%b in ("%%a") do echo   Desde otra PC del estudio: http://%%b:8000/ui/
)
echo.
echo   Para APAGARLO: abrí  apagar.bat
echo.
start "" http://localhost:8000/ui/

:fin
pause
