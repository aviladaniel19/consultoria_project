"""Almacenamiento de los archivos de las fuentes: disco local o S3 (o un emulador como LocalStack).

Sin configurar nada, los archivos subidos desde la web viven en `data/landing/`, como siempre. Si se
define `PLATAFORMA_LANDING_BUCKET`, al publicar una fuente su archivo se sube a ese bucket y la fuente
apunta a `s3://bucket/prefijo/nombre.csv`. Así los archivos sobreviven a un contenedor que se reinicia o
se reemplaza, y los comparten varias instancias.

La conexión usa las variables estándar de AWS (`AWS_ACCESS_KEY_ID`, `AWS_DEFAULT_REGION`…). Para un
emulador basta `AWS_ENDPOINT_URL=http://localhost:4566`; no hace falta ninguna variable propia.
"""
from __future__ import annotations

import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import get_settings

URI_S3 = re.compile(r"^s3://([^/]+)/(.+)$")


class AlmacenError(Exception):
    """Un problema con el almacenamiento que la persona puede entender y corregir."""


def es_s3(ruta: str | Path) -> bool:
    return str(ruta).startswith("s3://")


def partir(uri: str) -> tuple[str, str]:
    """'s3://bucket/a/b.csv' -> ('bucket', 'a/b.csv')"""
    m = URI_S3.match(uri)
    if not m:
        raise AlmacenError(f"«{uri}» no es una dirección s3://bucket/ruta válida.")
    return m.group(1), m.group(2)


def activo() -> bool:
    """True si los archivos subidos desde la web se guardan en S3."""
    return bool(get_settings().landing_bucket)


def uri_destino(nombre_archivo: str) -> str:
    """Dirección en S3 de un archivo de la fuente, según el bucket y el prefijo configurados."""
    s = get_settings()
    if not s.landing_bucket:
        raise AlmacenError("No hay un bucket configurado: define PLATAFORMA_LANDING_BUCKET.")
    prefijo = s.landing_prefix.strip("/")
    return f"s3://{s.landing_bucket}/{prefijo + '/' if prefijo else ''}{nombre_archivo}"


def en_almacen(uri: str) -> bool:
    """True si la dirección está dentro del bucket y el prefijo de la plataforma. Es lo único que la web
    puede reemplazar o borrar: una fuente escrita a mano que apunte a otro bucket no se toca."""
    s = get_settings()
    if not (s.landing_bucket and es_s3(uri)):
        return False
    bucket, clave = partir(uri)
    prefijo = s.landing_prefix.strip("/")
    return bucket == s.landing_bucket and clave.startswith(prefijo + "/" if prefijo else "") and ".." not in clave


@lru_cache
def _cliente() -> Any:
    try:
        import boto3
    except ImportError:
        raise AlmacenError("Falta boto3 para usar S3: pip install 'plataforma-datos[aws]'.") from None
    return boto3.client("s3")


def _codigo(e: Exception) -> str:
    """Código de error de S3. ClientError lo trae en `response`; S3UploadFailedError, solo en el texto."""
    respuesta = getattr(e, "response", None)
    if isinstance(respuesta, dict) and respuesta.get("Error", {}).get("Code"):
        return str(respuesta["Error"]["Code"])
    m = re.search(r"\((\w+)\)", str(e))
    return m.group(1) if m else ""


def _error(e: Exception, uri: str) -> AlmacenError:
    """Traduce los errores de boto3 a un mensaje claro, sin volcar la traza ni credenciales."""
    codigo, nombre = _codigo(e), type(e).__name__
    bucket = partir(uri)[0] if URI_S3.match(uri) else uri
    if codigo == "NoSuchBucket":
        return AlmacenError(f"El bucket «{bucket}» no existe. Créalo antes de usar S3.")
    if codigo in ("NoSuchKey", "404", "NotFound"):
        return AlmacenError(f"No se encontró {uri}. Revisa que el bucket y el archivo existan.")
    if codigo in ("AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch", "403"):
        return AlmacenError(f"Sin permiso para usar S3 en «{bucket}»: revisa las credenciales de AWS.")
    if nombre in ("NoCredentialsError", "PartialCredentialsError"):
        return AlmacenError("No hay credenciales de AWS: define AWS_ACCESS_KEY_ID y AWS_SECRET_ACCESS_KEY "
                            "(o un rol de IAM).")
    if nombre in ("EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError"):
        return AlmacenError("No se pudo conectar con S3. Si usas un emulador, ¿está encendido y es correcto "
                            "AWS_ENDPOINT_URL?")
    return AlmacenError(f"Falló la operación con S3 ({nombre}{': ' + codigo if codigo else ''}).")


def subir(local: Path, uri: str) -> None:
    bucket, clave = partir(uri)
    try:
        _cliente().upload_file(str(local), bucket, clave)
    except AlmacenError:
        raise
    except Exception as e:  # noqa: BLE001 — se traduce a un mensaje claro
        raise _error(e, uri) from None


def descargar(uri: str, destino: Path) -> None:
    bucket, clave = partir(uri)
    try:
        _cliente().download_file(bucket, clave, str(destino))
    except AlmacenError:
        raise
    except Exception as e:  # noqa: BLE001 — se traduce a un mensaje claro
        raise _error(e, uri) from None


def existe(uri: str) -> bool:
    bucket, clave = partir(uri)
    try:
        _cliente().head_object(Bucket=bucket, Key=clave)
        return True
    except Exception as e:  # noqa: BLE001 — se traduce a un mensaje claro
        if _codigo(e) in ("404", "NoSuchKey", "NotFound"):
            return False
        raise _error(e, uri) from None


def borrar(uri: str) -> None:
    bucket, clave = partir(uri)
    try:
        _cliente().delete_object(Bucket=bucket, Key=clave)
    except Exception as e:  # noqa: BLE001 — se traduce a un mensaje claro
        raise _error(e, uri) from None


@contextmanager
def copia_local(ruta: str | Path) -> Iterator[Path]:
    """Un archivo local para leer `ruta`. Si ya es local, es el mismo archivo; si está en S3, se baja a
    un temporal que se borra al salir. Así pandas lee igual de cualquiera de los dos."""
    if not es_s3(ruta):
        yield Path(ruta)
        return
    sufijo = Path(partir(str(ruta))[1]).suffix
    with tempfile.TemporaryDirectory(prefix="plataforma-s3-") as carpeta:
        destino = Path(carpeta) / f"archivo{sufijo}"
        descargar(str(ruta), destino)
        yield destino
