"""API de servicio: expone el catálogo y los datasets de las capas estandarizada y analítica.

Es genérica: no conoce ninguna fuente en particular. Lo que existe se
descubre en `meta.*` y en `information_schema`, así que cada fuente o modelo
dbt nuevo aparece aquí sin tocar código.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Literal
from uuid import UUID

import yaml
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.security import APIKeyHeader
from sqlalchemy import Connection, make_url, text
from sqlalchemy.exc import OperationalError

from .. import almacen, consultas, gobernanza, privacidad, usuarios
from ..config import acceso_abierto, claves_compartidas, get_settings, split_csv
from ..quality.mintic import servicio as calidad_mintic
from ..registry.models import SourceSpec
from ..seguridad import intentos_clave, peticion_no_permitida
from ..storage.db import bootstrap, get_engine
from ..web import instalar_frontend

log = logging.getLogger(__name__)
Layer = Literal["estandarizado", "analitico"]


def _sin_base_de_datos(error: OperationalError) -> str:
    """Mensaje accionable cuando la base de datos no responde al arrancar."""
    url = make_url(get_settings().database_url)
    pista = ""
    if url.host in (None, "localhost", "127.0.0.1", "::1") and "PLATAFORMA_DATABASE_URL" not in os.environ:
        pista = (" Se está usando la conexión local por defecto porque la variable de entorno "
                 "PLATAFORMA_DATABASE_URL no está definida: en un servicio desplegado (Render, etc.) "
                 "defínela con la URL de tu base PostgreSQL.")
    return (f"No se pudo conectar a PostgreSQL en {url.host}:{url.port or 5432} "
            f"(base «{url.database}»).{pista} Detalle: {str(error.orig).splitlines()[0]}")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        bootstrap(get_engine())
    except OperationalError as e:
        log.critical(_sin_base_de_datos(e))
        raise SystemExit(3) from None          # sin base de datos no hay servicio: salir sin traceback
    if acceso_abierto():
        log.warning("Modo abierto_local: no se pide ingreso. Solo para este equipo; no lo publiques en una red.")
    else:
        with get_engine().begin() as conn:
            usuarios.purgar(conn)
            sin_superadmin = not usuarios.hay_superadmin(conn)
        if sin_superadmin:
            log.error("No hay ningún superadministrador activo: nadie puede aprobar cuentas. Crea uno con "
                      "`plataforma crear-superadmin --correo ... --nombre ...`.")
    if claves_compartidas():
        log.warning("PLATAFORMA_API_KEYS y PLATAFORMA_ADMIN_KEYS ya no dan acceso: cada persona crea su clave en «Mi "
                    "cuenta». Bórralas del .env o de las variables del servidor.")
    yield


app = FastAPI(
    title="Plataforma de datos",
    version="0.1.0",
    description="Catálogo de fuentes, ejecuciones, calidad y datasets modelados. "
                "Todos los endpoints salvo /health piden la cabecera X-API-Key con una clave personal, que cada "
                "cuenta crea en «Mi cuenta» de la web. La clave tiene los permisos de la cuenta y vence.",
    lifespan=lifespan,
)
if origins := split_csv(get_settings().cors_origins):
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET"],
                       allow_headers=["X-API-Key"])



@app.middleware("http")
async def mismo_sitio(request: Request, call_next):
    if motivo := peticion_no_permitida(request.method, request.url.path, request.headers):
        return PlainTextResponse(motivo, 403)
    # quién origina las solicitudes a S3 de esta petición (recibo de AWS); la cuenta se completa al identificarla
    almacen.uso.set(almacen.Uso("api" if request.headers.get("x-api-key") else "web"))
    return await call_next(request)


_api_key = APIKeyHeader(name="X-API-Key", auto_error=False)


def _buscar_clave(key: str) -> usuarios.Usuario | None:
    with get_engine().begin() as conn:
        return usuarios.usuario_de_clave_api(conn, key)


def require_key(request: Request, key: str | None = Security(_api_key)) -> usuarios.Usuario:
    """La cuenta dueña de la clave personal de X-API-Key, salvo en modo abierto_local. La clave tiene los permisos que
    la cuenta tenga hoy: si la desactivan, le quitan el permiso «api» o la clave vence, deja de servir.
    Tras varias claves incorrectas desde una misma IP responde 429 un rato (contra la fuerza bruta)."""
    if acceso_abierto():
        return usuarios.LOCAL
    ip = request.client.host if request.client else "desconocida"
    if espera := intentos_clave.bloqueado(ip):
        raise HTTPException(429, "demasiadas claves incorrectas; intenta más tarde",
                            headers={"Retry-After": str(espera)})
    u = _buscar_clave(key) if key else None
    if u is None:
        if key:                               # solo cuenta como intento una clave equivocada
            intentos_clave.fallo(ip)
        raise HTTPException(401, "falta la cabecera X-API-Key o la clave no es válida, venció o fue revocada",
                            headers={"WWW-Authenticate": "APIKey"})
    almacen.uso_actual().cuenta = u.id
    return u


def es_administracion(u: usuarios.Usuario = Depends(require_key)) -> bool:
    return u.es_admin


router = APIRouter(dependencies=[Depends(require_key)])


def db():
    with get_engine().connect() as conn:
        yield conn


def rows(result) -> list[dict[str, Any]]:
    return [dict(r._mapping) for r in result]


# ---------------------------------------------------------------------- salud
@app.get("/health", tags=["sistema"])
def health(conn: Connection = Depends(db)) -> dict[str, str]:
    conn.execute(text("SELECT 1"))
    return {"status": "ok"}


# -------------------------------------------------------------------- catálogo
@router.get("/sources", tags=["catálogo"])
def list_sources(tag: str | None = None, conn: Connection = Depends(db)) -> list[dict[str, Any]]:
    q = text("""
        SELECT s.name, s.description, s.owner, s.tags, s.type, s.enabled, s.updated_at,
               st.cursor_value, st.updated_at AS cursor_updated_at,
               r.status AS last_status, r.finished_at AS last_run_at, r.records_loaded AS last_records,
               (SELECT max(version) FROM meta.schema_versions v WHERE v.source_name = s.name) AS schema_version
        FROM meta.sources s
        LEFT JOIN meta.state st ON st.source_name = s.name
        LEFT JOIN LATERAL (
            SELECT status, finished_at, records_loaded FROM meta.runs
            WHERE source_name = s.name ORDER BY started_at DESC LIMIT 1
        ) r ON true
        WHERE (CAST(:tag AS text) IS NULL OR CAST(:tag AS text) = ANY(s.tags))
        ORDER BY s.name
    """)
    return rows(conn.execute(q, {"tag": tag}))


@router.get("/sources/{name}", tags=["catálogo"])
def source_detail(name: str, admin: bool = Depends(es_administracion),
                  conn: Connection = Depends(db)) -> dict[str, Any]:
    src = conn.execute(text("SELECT * FROM meta.sources WHERE name = :n"), {"n": name}).first()
    if not src:
        raise HTTPException(404, f"fuente '{name}' no registrada")
    schema = conn.execute(text("""
        SELECT version, columns, added, retyped, detected_at FROM meta.schema_versions
        WHERE source_name = :n ORDER BY version DESC LIMIT 1
    """), {"n": name}).first()
    perfiles: list[dict[str, Any]] = []
    if admin:                                   # los perfiles son de administración
        perfiles = privacidad.perfiles_visibles(conn, name, rows(conn.execute(text("""
            SELECT p.* FROM meta.column_profiles p
            WHERE p.run_id = (SELECT run_id FROM meta.runs WHERE source_name = :n AND records_loaded > 0
                              ORDER BY started_at DESC LIMIT 1)
            ORDER BY p.column_name
        """), {"n": name})))
    return {
        "source": dict(src._mapping),
        "schema": dict(schema._mapping) if schema else None,
        "last_profile": perfiles,
    }


@router.get("/sources/{name}/calidad-mintic", tags=["calidad"])
def calidad_mintic_fuente(name: str, conn: Connection = Depends(db)) -> dict[str, Any]:
    """Evaluación de calidad según MinTIC de la última carga: reporte antes y después de la
    limpieza (score_global, nivel_cumplimiento, criterios_evaluados, hallazgos_errores) y comparativo."""
    reporte = calidad_mintic.ultimo(conn, name)
    if reporte is None:
        raise HTTPException(404, f"la fuente '{name}' no tiene evaluación de calidad; se genera en cada carga")
    return reporte


@router.get("/sources/{name}/contrato.odcs.yaml", tags=["gobernanza"], response_class=PlainTextResponse)
def contrato_odcs(name: str, conn: Connection = Depends(db)) -> PlainTextResponse:
    """Contrato del dataset publicado según el Open Data Contract Standard v3.2.0: esquema, llave, reglas
    de calidad, roles, finalidad, clasificación (Ley 1712) y tratamiento de los datos personales."""
    fila = conn.execute(text("SELECT spec FROM meta.sources WHERE name = :n"), {"n": name}).first()
    if not fila:
        raise HTTPException(404, f"la fuente '{name}' no existe")
    columnas = consultas.columnas(conn, "estandarizado", name)
    if not columnas:
        raise HTTPException(404, f"la fuente '{name}' todavía no tiene un dataset publicado")
    construida = conn.execute(text("SELECT columnas, construida_por FROM meta.construcciones WHERE tabla = :t"),
                              {"t": f"estandarizado.{name}"}).first()
    nombres, duenio = ((construida[0] or {}), construida[1]) if construida else ({}, None)
    contrato = gobernanza.contrato_odcs(SourceSpec.model_validate(fila[0]), columnas, nombres,
                                        aplica=duenio != "dbt")
    cuerpo = yaml.safe_dump(contrato, sort_keys=False, allow_unicode=True)
    return PlainTextResponse(cuerpo, media_type="application/yaml; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{name}.odcs.yaml"'})


@router.get("/sources/{name}/schema-history", tags=["catálogo"])
def schema_history(name: str, conn: Connection = Depends(db)) -> list[dict[str, Any]]:
    return rows(conn.execute(text("""
        SELECT version, added, retyped, detected_at, run_id FROM meta.schema_versions
        WHERE source_name = :n ORDER BY version
    """), {"n": name}))


@router.get("/sources/{name}/runs", tags=["ejecuciones"])
def source_runs(name: str, limit: int = Query(20, ge=1, le=200), conn: Connection = Depends(db)):
    return rows(conn.execute(text("""
        SELECT * FROM meta.runs WHERE source_name = :n ORDER BY started_at DESC LIMIT :l
    """), {"n": name, "l": limit}))


@router.get("/sources/{name}/profile-history/{column}", tags=["calidad"])
def profile_history(name: str, column: str, admin: bool = Depends(es_administracion),
                    conn: Connection = Depends(db)):
    """Serie del perfil de una columna a lo largo de las cargas: insumo para detectar derivas. Solo para
    administración; en las columnas protegidas, solo conteos."""
    if not admin:
        raise HTTPException(403, "los perfiles de columnas requieren una clave de administración")
    serie = rows(conn.execute(text("""
        SELECT r.started_at, p.n, p.null_rate, p.n_distinct, p.mean, p.std, p.p50, p.min_value, p.max_value
        FROM meta.column_profiles p JOIN meta.runs r USING (run_id)
        WHERE p.source_name = :n AND p.column_name = :c ORDER BY r.started_at
    """), {"n": name, "c": column}))
    return privacidad.perfiles_visibles(conn, name, serie, columna=column)


@router.get("/runs/{run_id}/quality", tags=["calidad"])
def run_quality(run_id: UUID, conn: Connection = Depends(db)):
    return rows(conn.execute(text(
        "SELECT * FROM meta.quality_results WHERE run_id = :r ORDER BY passed, column_name"
    ), {"r": run_id}))


# --------------------------------------------------------------------- datasets
FILTRO_AYUDA = ("Repetible. Formato columna:operador:valor, con operador entre "
                + ", ".join(consultas.OPERADORES) + ". Ej.: departamento:eq:Antioquia")


def _filtros(filtro: list[str]) -> list[consultas.Filtro]:
    try:
        return [consultas.Filtro.desde_texto(f) for f in filtro]
    except consultas.ConsultaInvalida as e:
        raise HTTPException(400, str(e)) from None


@router.get("/datasets", tags=["datasets"])
def list_datasets(layer: Layer | None = None, conn: Connection = Depends(db)):
    return consultas.tablas(conn, layer)


@router.get("/datasets/{layer}/{name}", tags=["datasets"])
def read_dataset(
    layer: Layer,
    name: str,
    limit: int = Query(100, ge=1, le=10_000),
    offset: int = Query(0, ge=0),
    order_by: str | None = Query(None, description="Columna; prefijo '-' para descendente"),
    filtro: list[str] = Query([], description=FILTRO_AYUDA),
    conn: Connection = Depends(db),
):
    try:
        return consultas.leer_tabla(conn, layer, name, _filtros(filtro), order_by, limit, offset)
    except consultas.TablaNoExiste as e:
        raise HTTPException(404, str(e)) from None
    except consultas.ConsultaInvalida as e:
        raise HTTPException(400, str(e)) from None


@router.get("/datasets/{layer}/{name}/csv", tags=["datasets"])
def download_dataset(
    layer: Layer,
    name: str,
    order_by: str | None = Query(None, description="Columna; prefijo '-' para descendente"),
    filtro: list[str] = Query([], description=FILTRO_AYUDA),
    sep: Literal[",", ";"] = Query(",", description="';' para Excel con configuración regional de Colombia"),
    conn: Connection = Depends(db),
):
    """Descarga el dataset completo (o filtrado) en CSV UTF-8."""
    try:
        sql, params, encabezado = consultas.preparar_exportacion(conn, layer, name, _filtros(filtro), order_by)
    except consultas.TablaNoExiste as e:
        raise HTTPException(404, str(e)) from None
    except consultas.ConsultaInvalida as e:
        raise HTTPException(400, str(e)) from None
    return StreamingResponse(
        consultas.transmitir_csv(conn.engine, sql, params, encabezado, sep),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{layer}_{name}.csv"'},
    )


app.include_router(router)
instalar_frontend(app)
