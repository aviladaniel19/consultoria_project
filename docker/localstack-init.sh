#!/bin/sh
# LocalStack ejecuta este script cuando termina de arrancar (carpeta ready.d). Crea el bucket donde la
# plataforma guarda los archivos subidos. El emulador no conserva nada al reiniciarse, así que el bucket
# se vuelve a crear cada vez. En AWS real el bucket lo crea quien administra la cuenta, no la aplicación.
set -e
awslocal s3 mb "s3://${PLATAFORMA_LANDING_BUCKET:-plataforma-landing}" || true
