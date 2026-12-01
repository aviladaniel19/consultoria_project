"""Almacenamiento de los archivos de las fuentes: disco local o S3 (o un emulador como LocalStack).

Sin configurar nada, los archivos subidos desde la web viven en `data/landing/`, como siempre. Si se
define `PLATAFORMA_LANDING_BUCKET`, al publicar una fuente su archivo se sube a ese bucket y la fuente
apunta a `s3://bucket/prefijo/nombre.csv`. Así los archivos sobreviven a un contenedor que se reinicia o
se reemplaza, y los comparten varias instancias.

La conexión usa las variables estándar de AWS (`AWS_ACCESS_KEY_ID`, `AWS_DEFAULT_REGION`…). Para un
emulador basta `AWS_ENDPOINT_URL=http://localhost:4566`; no hace falta ninguna variable propia.

Con un emulador, cada solicitud que boto3 envía queda anotada en `meta.uso_s3` (operación, archivo, bytes, quién y
desde dónde), por sesión del emulador. Con eso se arma el recibo de AWS (`costos_aws.recibo`).
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import get_settings

log = logging.getLogger(__name__)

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
    cliente = boto3.client("s3")
    # Cada llamada real a S3 (no la operación de alto nivel: upload_file puede ser varias) se anota para el recibo.
    cliente.meta.events.register("before-parameter-build.s3", _antes_de_llamar)
    cliente.meta.events.register("after-call.s3", _despues_de_llamar)
    return cliente


# ================================================================================ uso para el recibo de AWS
@dataclass
class Uso:
    """Quién origina las solicitudes a S3 en este contexto. La web lo fija por petición; una tarea en segundo plano
    hereda el de quien la lanzó. Es mutable a propósito: la web conoce la cuenta después de abrir la petición."""
    origen: str = "sistema"          # web, api, tarea, cli, recibo, sistema
    cuenta: int | None = None


uso: ContextVar[Uso | None] = ContextVar("uso_s3", default=None)


def uso_actual() -> Uso:
    return uso.get() or Uso()


@contextmanager
def como(origen: str, cuenta: int | None = None) -> Iterator[Uso]:
    """Las solicitudes dentro del bloque se anotan con este origen (y esta cuenta, si se da)."""
    anterior = uso_actual()
    token = uso.set(Uso(origen, cuenta if cuenta is not None else anterior.cuenta))
    try:
        yield uso.get()
    finally:
        uso.reset(token)


@dataclass(frozen=True)
class SesionEmulador:
    id: str
    inicio: datetime
    version: str
    endpoint: str


_sesion: tuple[float, SesionEmulador | None] = (0.0, None)
_candado_sesion = threading.Lock()
SESION_TTL_S = 30          # se vuelve a preguntar al emulador; un reinicio se nota en menos de medio minuto


def endpoint_emulador() -> str | None:
    """La dirección del emulador si hay uno configurado (AWS_ENDPOINT_URL); None con AWS real."""
    return os.environ.get("AWS_ENDPOINT_URL") or None


def leer_sesion(endpoint: str) -> SesionEmulador | None:
    """La sesión de LocalStack según `/_localstack/info`: su id cambia cada vez que el emulador arranca; el inicio
    sale de la hora del emulador menos el tiempo que lleva encendido. None si no responde."""
    try:
        with urllib.request.urlopen(f"{endpoint.rstrip('/')}/_localstack/info", timeout=3) as r:
            info = json.load(r)
        ahora = datetime.fromisoformat(info["server_time_utc"]).replace(tzinfo=UTC)
        return SesionEmulador(str(info["session_id"]), ahora - timedelta(seconds=float(info.get("uptime") or 0)),
                              str(info.get("version", "")), endpoint)
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("no se pudo leer la sesión del emulador en %s", endpoint)
        return None


def sesion_emulador() -> SesionEmulador | None:
    """La sesión actual del emulador configurado, consultada como mucho cada SESION_TTL_S segundos."""
    global _sesion
    endpoint = endpoint_emulador()
    if not endpoint:
        return None
    with _candado_sesion:
        cuando, sesion = _sesion
        if sesion and sesion.endpoint == endpoint and time.monotonic() - cuando < SESION_TTL_S:
            return sesion
        sesion = leer_sesion(endpoint)
        _sesion = (time.monotonic(), sesion)
        return sesion


def _largo(cuerpo: Any) -> int | None:
    if cuerpo is None:
        return None
    try:
        return len(cuerpo)
    except TypeError:
        pass
    try:                                     # un archivo abierto: su tamaño desde la posición actual
        actual = cuerpo.tell()
        fin = cuerpo.seek(0, os.SEEK_END)
        cuerpo.seek(actual)
        return fin - actual
    except (AttributeError, OSError, ValueError):
        return None


def _antes_de_llamar(params: dict[str, Any], context: dict[str, Any], **_: Any) -> None:
    context["plataforma_uso"] = {"bucket": params.get("Bucket"), "clave": params.get("Key"),
                                 "subida": _largo(params.get("Body"))}


def _despues_de_llamar(http_response: Any, parsed: dict[str, Any], model: Any, context: dict[str, Any],
                       **_: Any) -> None:
    """Anota la solicitud. Nunca interrumpe la operación: si no se puede anotar, queda en el log del servicio."""
    try:
        if not endpoint_emulador():
            return
        datos = context.get("plataforma_uso", {})
        bajada = (parsed or {}).get("ContentLength") if model.name == "GetObject" else None
        registrar_uso(model.name, datos.get("bucket"), datos.get("clave"), datos.get("subida"), bajada,
                      getattr(http_response, "status_code", None))
    except Exception:
        log.exception("no se pudo anotar la solicitud a S3 para el recibo")


def fuente_de(clave: str | None) -> str | None:
    """La fuente a la que pertenece un archivo del bucket: la plataforma lo nombra `prefijo/<fuente>.<ext>`."""
    if not clave:
        return None
    return Path(clave).stem or None


def registrar_uso(operacion: str, bucket: str | None, clave: str | None, subida: int | None, bajada: int | None,
                  estado: int | None) -> None:
    from sqlalchemy import text

    from .storage.db import get_engine

    sesion = sesion_emulador()
    if sesion is None:
        return
    quien = uso_actual()
    with get_engine().begin() as conn:
        conn.execute(text("""
            INSERT INTO meta.sesiones_emulador (id, inicio, version, endpoint, bucket)
            VALUES (:id, :inicio, :version, :endpoint, :bucket)
            ON CONFLICT (id) DO UPDATE SET visto_en = now(), bucket = coalesce(excluded.bucket, meta.sesiones_emulador.bucket)
        """), {"id": sesion.id, "inicio": sesion.inicio, "version": sesion.version, "endpoint": sesion.endpoint,
               "bucket": bucket})
        conn.execute(text("""
            INSERT INTO meta.uso_s3 (sesion, operacion, bucket, clave, fuente, bytes_subida, bytes_bajada, estado,
                                     cuenta_id, origen)
            VALUES (:s, :op, :b, :k, :f, :sub, :baj, :e, :c, :o)
        """), {"s": sesion.id, "op": operacion, "b": bucket, "k": clave, "f": fuente_de(clave), "sub": subida,
               "baj": bajada, "e": estado, "c": quien.cuenta, "o": quien.origen})


def listar_bucket(bucket: str | None = None) -> list[dict[str, Any]]:
    """Los objetos del bucket, para medir el almacenamiento del recibo. Estas solicitudes se anotan con origen
    «recibo» y no se cobran en él: medir no debe cambiar lo medido."""
    bucket = bucket or get_settings().landing_bucket
    if not bucket:
        return []
    objetos: list[dict[str, Any]] = []
    with como("recibo"):
        try:
            for pagina in _cliente().get_paginator("list_objects_v2").paginate(Bucket=bucket):
                for o in pagina.get("Contents", []):
                    objetos.append({"clave": o["Key"], "bytes": o["Size"], "modificado": o["LastModified"]})
        except AlmacenError:
            raise
        except Exception as e:  # noqa: BLE001 — se traduce a un mensaje claro
            raise _error(e, f"s3://{bucket}/") from None
    return objetos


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


def _transferencia() -> Any:
    """Subidas y bajadas en el hilo de quien las pide: así cada solicitud se anota a su nombre en el recibo (boto3, por
    defecto, las reparte en hilos propios, que no heredan ese contexto). Para los archivos de las fuentes basta."""
    from boto3.s3.transfer import TransferConfig

    return TransferConfig(use_threads=False)


def subir(local: Path, uri: str) -> None:
    bucket, clave = partir(uri)
    try:
        _cliente().upload_file(str(local), bucket, clave, Config=_transferencia())
    except AlmacenError:
        raise
    except Exception as e:  # noqa: BLE001 — se traduce a un mensaje claro
        raise _error(e, uri) from None


def descargar(uri: str, destino: Path) -> None:
    bucket, clave = partir(uri)
    try:
        _cliente().download_file(bucket, clave, str(destino), Config=_transferencia())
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
