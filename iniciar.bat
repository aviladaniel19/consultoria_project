@echo off
rem Inicia plataforma-datos: Docker Desktop, PostgreSQL y la API.
rem Uso: doble clic, o "iniciar.bat" desde una terminal en cualquier carpeta.
rem   iniciar.bat        los archivos que se suben se guardan en el disco (data\landing)
rem   iniciar.bat aws    los archivos se guardan en S3 simulado con LocalStack (necesita .env.localstack)
rem Las pausas usan ping y no timeout: timeout falla si la entrada esta redirigida (tareas programadas).
setlocal
cd /d "%~dp0"
title plataforma-datos

set "MODO=local"
if /i "%~1"=="aws" set "MODO=aws"
if not "%~1"=="" if /i not "%~1"=="aws" (
    echo.
    echo  Opcion desconocida: %~1
    echo  Uso:  iniciar.bat      ^(archivos en el disco^)
    echo        iniciar.bat aws  ^(archivos en el emulador de AWS^)
    goto fallo
)

echo.
echo  === plataforma-datos ===
if "%MODO%"=="aws" echo  Modo: emulador de AWS ^(LocalStack^)
echo.

rem --- 1. Configuracion --------------------------------------------------------
if not exist ".env" (
    echo  No existe .env: se crea a partir de .env.example
    copy /y ".env.example" ".env" >nul
)
findstr /r /c:"^PLATAFORMA_ACCESO=usuarios" ".env" >nul
if errorlevel 1 (
    echo  AVISO: modo local, no se pide ingreso. El puerto solo se abre en este equipo.
    echo         Para probar cuentas y roles pon PLATAFORMA_ACCESO=usuarios en .env. Ver README, seccion Cuentas.
    echo.
) else (
    echo  Modo con cuentas. Si es la primera vez, crea el superadministrador:
    echo     docker compose run --rm cli crear-superadmin --correo tu@correo --nombre "Tu nombre"
    echo.
)

if not "%MODO%"=="aws" goto config_lista
if not exist ".env.localstack" goto sin_token
findstr /r /c:"^LOCALSTACK_AUTH_TOKEN=..*" ".env.localstack" >nul
if errorlevel 1 goto sin_token
:config_lista

rem --- 2. Docker Desktop -------------------------------------------------------
docker info >nul 2>&1
if not errorlevel 1 goto docker_listo

if not exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" (
    echo  ERROR: no se encontro Docker Desktop. Instalalo desde https://www.docker.com/
    goto fallo
)
echo  Iniciando Docker Desktop...
start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
set /a intentos=0
:esperar_docker
ping -n 6 127.0.0.1 >nul
docker info >nul 2>&1
if not errorlevel 1 goto docker_listo
set /a intentos+=1
if %intentos% lss 36 goto esperar_docker
echo  ERROR: Docker Desktop no respondio en 3 minutos. Abrelo a mano y vuelve a ejecutar este archivo.
goto fallo

:docker_listo
echo  Docker listo.

rem --- 3. Base de datos y API --------------------------------------------------
rem --build reconstruye la imagen solo si el codigo cambio (con cache tarda segundos)
if "%MODO%"=="aws" goto levantar_aws
echo  Levantando PostgreSQL y la API (si el codigo cambio, primero actualiza la imagen)...
rem en este modo no se usa el emulador: si quedo encendido de una vez anterior, se apaga
docker compose --profile aws stop localstack >nul 2>&1
docker compose up -d --build db api
if errorlevel 1 goto fallo_compose
findstr /s /m /c:"path: s3://" sources\*.yml >nul 2>&1
if not errorlevel 1 (
    echo.
    echo  AVISO: hay fuentes cuyo archivo esta en S3 simulado. Sin el emulador no se pueden
    echo         actualizar. Inicia con "iniciar.bat aws" para usarlas.
)
goto esperar_la_api

:levantar_aws
echo  Levantando PostgreSQL, la API y el emulador de AWS ^(tarda un poco mas^)...
docker compose -f docker-compose.yml -f docker-compose.aws.yml --profile aws up -d --build db api localstack
if errorlevel 1 goto fallo_compose

:esperar_la_api

rem --- 4. Esperar a que la API responda ---------------------------------------
echo  Esperando a la API...
set /a intentos=0
:esperar_api
curl -sf http://localhost:8000/health >nul 2>&1
if not errorlevel 1 goto api_lista
set /a intentos+=1
if %intentos% geq 30 (
    echo  ERROR: la API no respondio en 60 segundos. Ultimas lineas del registro:
    docker compose logs --tail 20 api
    goto fallo
)
ping -n 3 127.0.0.1 >nul
goto esperar_api

:api_lista
echo.
echo  Servicio en marcha:
echo    Plataforma web ..... http://localhost:8000
echo    API y documentacion  http://localhost:8000/docs
echo    PostgreSQL ......... localhost:5432  (base: plataforma)
if "%MODO%"=="aws" (
    echo    Emulador de AWS .... http://localhost:4566/_localstack/health
    echo.
    echo  MODO AWS: los archivos que subas desde la web se guardan en el bucket plataforma-landing
    echo  del emulador. Para volver al disco local: iniciar.bat
    echo.
    echo  Recibo de AWS ...... http://localhost:8000/recibo-aws  lo que costaria cada sesion en AWS real
    echo  Para compararlo con el log del emulador, antes de detenerlo o recrearlo:
    echo     .venv\Scripts\plataforma recibo-aws conciliar
) else (
    echo.
    echo  MODO LOCAL: los archivos que subas se guardan en la carpeta data\landing.
    echo  Para probar con el emulador de AWS: iniciar.bat aws
)
echo.
echo  Para empezar, abre http://localhost:8000/cargar y sube un archivo o conecta una API.
echo  Hay datos de prueba en la carpeta ejemplos\
echo  Comandos utiles:
echo    Cargar por terminal  docker compose run --rm cli ingest --all
echo    Ver registros ...... docker compose logs -f api
if "%MODO%"=="aws" (
    echo    Detener ............ docker compose --profile aws down
) else (
    echo    Detener ............ docker compose down
)
echo.
pause
endlocal
exit /b 0

:sin_token
echo.
echo  ERROR: el modo aws necesita tu token de LocalStack en el archivo .env.localstack:
echo           LOCALSTACK_AUTH_TOKEN=ls-xxxx-xxxx
echo         Ver README, seccion "Archivos en S3 y pruebas con un emulador de AWS".
goto fallo

:fallo_compose
echo  ERROR: docker compose no pudo levantar los servicios. Revisa el mensaje de arriba.

:fallo
echo.
pause
endlocal
exit /b 1
