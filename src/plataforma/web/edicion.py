"""Editar un dataset ya cargado: columnas (quitar, renombrar, describir, agregar desde otro archivo)
y registros (agregar un archivo, traer más de una API o escribir filas a mano).

Todo es para administradores. Las reglas y validaciones están en `plataforma.edicion`; aquí solo
se reciben los formularios, se lanzan las cargas en segundo plano y se muestran los resultados.
"""
from __future__ import annotations

import dataclasses
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import Engine, text

from .. import consultas, edicion, publicacion
from ..config import get_settings
from ..edicion import EdicionError
from ..ingestion import archivos
from ..ingestion.engine import IngestionError, RunResult, run_source
from ..quality.mintic import servicio as calidad_mintic
from ..registry.models import CLASIFICACIONES, NATURALEZAS, TRATAMIENTOS, SourceSpec
from ..storage import catalog
from ..storage.db import get_engine
from . import datos, tareas
from .carga import _guardar_subida, _rutas, _spec, admin
from .rutas import hay_sesion, render

log = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)

MENSAJES = {
    "columnas": "Listo: el dataset se publicó de nuevo con los cambios en las columnas.",
    "gobernanza": "Listo: se guardó la gobernanza y el dataset se publicó de nuevo con el tratamiento de los datos.",
    "sin_cambios": "No había cambios por guardar.",
}
AYUDA_TIPO = {"numeric": "número, por ejemplo 1250,5", "datetime": "fecha AAAA-MM-DD", "boolean": "Sí o No",
              "text": "texto", "unknown": "texto"}


# ------------------------------------------------------------------------ utilidades
def _error_pagina(request: Request, titulo: str, mensaje: str, status: int = 400):
    return render(request, "error.html", status, titulo=titulo, mensaje=mensaje, seccion="salud",
                  con_sesion=hay_sesion(request))


def _verificar_libre(nombre: str) -> None:
    if nombre in tareas.en_curso():
        raise HTTPException(409, "La fuente se está cargando; espera a que termine.")


def _esquema_y_orden(engine: Engine, nombre: str) -> tuple[dict[str, str], list[str], dict[str, str], str | None]:
    """Columnas de la fuente con su tipo, el orden publicado, los nombres publicados y quién construye la tabla."""
    with engine.connect() as conn:
        esquema = (catalog.latest_schema(conn, nombre) or (0, {}))[1]
        orden = publicacion.orden_columnas(conn, f"estandarizado.{nombre}")
        fila = conn.execute(text("SELECT columnas, construida_por FROM meta.construcciones "
                                             "WHERE tabla = :t"), {"t": f"estandarizado.{nombre}"}).first()
    return esquema, orden, (fila[0] if fila else None) or {}, (fila[1] if fila else None)


def _pagina(request: Request, nombre: str, spec: SourceSpec | None = None, *, error: str | None = None,
            donde: str | None = None, mensaje: str | None = None, form: dict[str, dict[str, Any]] | None = None,
            status: int = 200, form_gobierno: dict[str, dict[str, str]] | None = None,
            campos_gobierno: dict[str, str] | None = None):
    spec = spec or _spec(nombre)
    engine = get_engine()
    with engine.connect() as conn:
        try:
            f = datos.ficha(conn, "estandarizado", nombre)
        except consultas.TablaNoExiste:
            return _error_pagina(request, "Todavía no hay datos publicados",
                                 "Esta fuente aún no tiene un dataset publicado. Revisa su carga en Salud.", 404)
        personales = calidad_mintic.columnas_con_datos_personales(conn, nombre)
    esquema, orden, publicadas, duenio = _esquema_y_orden(engine, nombre)
    columnas = edicion.columnas_de_edicion(spec, esquema, orden, publicadas, personales)
    if form:     # lo que el usuario había escrito cuando hubo un error: no se pierde
        columnas = [dataclasses.replace(c, **form[c.origen]) if c.origen in form else c for c in columnas]
    politicas = []
    for c in columnas:
        if not c.incluida:
            continue
        p = spec.governance.columns.get(c.origen)
        sugerida = p is None and c.personal and duenio != "dbt"  # detectada por MinTIC y sin política: se propone seudonimizar
        politicas.append({"origen": c.origen, "publicada": c.publicada, "personal": c.personal, "sugerida": sugerida,
                          "naturaleza": p.classification if p else ("personal" if sugerida else "publico"),
                          "tratamiento": p.treatment if p else ("seudonimizar" if sugerida else "publicar")})
    if form_gobierno:
        politicas = [{**x, **form_gobierno.get(x["origen"], {})} for x in politicas]
    return render(request, "editar.html", status, seccion="salud", con_sesion=hay_sesion(request), f=f, spec=spec,
                  columnas=columnas, error=error, donde=donde, dbt=duenio == "dbt", max_mb=get_settings().max_subida_mb,
                  mensaje=MENSAJES.get(mensaje or "", None), personales=sorted(personales), politicas=politicas,
                  gobierno=campos_gobierno or {}, hay_sal=get_settings().sal_seudonimos is not None)


@router.get("/fuentes/{nombre}/editar")
def editar(request: Request, nombre: str, msg: str | None = None, _a: None = Depends(admin)):
    return _pagina(request, nombre, mensaje=msg)


# ------------------------------------------------------------------------- columnas
@router.post("/fuentes/{nombre}/columnas")
def guardar_columnas(request: Request, nombre: str, col: list[str] = Form([]), incluir: list[str] = Form([]),
                     publicada: list[str] = Form([]), desc: list[str] = Form([]), _a: None = Depends(admin)):
    spec = _spec(nombre)
    _verificar_libre(nombre)
    engine = get_engine()
    _, _, _, duenio = _esquema_y_orden(engine, nombre)
    if duenio == "dbt":
        return _pagina(request, nombre, spec, status=400, donde="columnas",
                       error="Las columnas de este dataset las define un modelo de dbt: edítalas allí.")
    ruta = get_settings().sources_dir / f"{nombre}.yml"
    form = {c: {"incluida": c in incluir, "publicada": p, "descripcion": d}
            for c, p, d in zip(col, publicada, desc, strict=False)}
    original = ruta.read_text(encoding="utf-8")
    esquema = _esquema_y_orden(engine, nombre)[0]
    try:
        nueva, cambios = edicion.aplicar_columnas(ruta, spec, col, incluir, dict(zip(col, publicada, strict=False)),
                                                  dict(zip(col, desc, strict=False)), validas=esquema)
    except EdicionError as e:
        return _pagina(request, nombre, spec, error=str(e), donde="columnas", form=form, status=400)
    if not cambios:
        return RedirectResponse(f"/fuentes/{nombre}/editar?msg=sin_cambios", 303)
    try:
        with engine.begin() as conn:
            catalog.register_source(conn, nueva)           # el catálogo guarda la configuración vigente
        pub = publicacion.publicar(engine, nueva)
        with engine.begin() as conn:
            catalog.agregar_nota(conn, f"estandarizado.{nombre}", "tratamiento", cambios.texto(), "Plataforma",
                                 automatica=True)
    except Exception as e:
        ruta.write_text(original, encoding="utf-8")        # si no se pudo publicar, la configuración no cambia
        log.exception("no se pudo publicar %s con los cambios de columnas", nombre)
        return _pagina(request, nombre, spec, status=400, donde="columnas", form=form,
                       error=f"No se pudo publicar con esos cambios, así que no se guardaron: {e}")
    if pub:
        # la calidad se vuelve a medir aparte: con tablas grandes tarda y no debe frenar la respuesta
        threading.Thread(target=calidad_mintic.reevaluar, args=(engine, nueva, pub.nombres), daemon=True).start()
    return RedirectResponse(f"/fuentes/{nombre}/editar?msg=columnas", 303)


# ------------------------------------------------------------------------ gobernanza
@router.post("/fuentes/{nombre}/gobernanza")
def guardar_gobernanza(request: Request, nombre: str, owner: str = Form(""), steward: str = Form(""),
                       purpose: str = Form(""), legal_basis: str = Form(""), classification: str = Form("publica"),
                       retention_months: str = Form(""), gcol: list[str] = Form([]), gnat: list[str] = Form([]),
                       gtrat: list[str] = Form([]), _a: None = Depends(admin)):
    spec = _spec(nombre)
    _verificar_libre(nombre)
    engine = get_engine()
    campos = {"owner": owner, "steward": steward, "purpose": purpose, "legal_basis": legal_basis,
              "classification": classification, "retention_months": retention_months}
    politicas = {c: (n, tr) for c, n, tr in zip(gcol, gnat, gtrat, strict=False)}
    form = {c: {"naturaleza": n, "tratamiento": tr, "sugerida": False} for c, (n, tr) in politicas.items()}

    def volver(error: str):
        return _pagina(request, nombre, spec, error=error, donde="gobernanza", status=400, form_gobierno=form,
                       campos_gobierno=campos)

    if classification not in CLASIFICACIONES or any(n not in NATURALEZAS or tr not in TRATAMIENTOS
                                                    for n, tr in politicas.values()):
        return volver("Hay una opción que no existe en el formulario. Recarga la página y vuelve a intentarlo.")
    if any(tr != "publicar" for _, tr in politicas.values()) and _esquema_y_orden(engine, nombre)[3] == "dbt":
        return volver("Este dataset lo construye un modelo de dbt, que no aplica el tratamiento: seudonimiza o "
                      "enmascara en el modelo. Aquí deja «Publicar tal cual».")
    ruta = get_settings().sources_dir / f"{nombre}.yml"
    original = ruta.read_text(encoding="utf-8")
    try:
        nueva, cambios = edicion.aplicar_gobernanza(ruta, spec, campos, politicas,
                                                    validas=_esquema_y_orden(engine, nombre)[0])
    except EdicionError as e:
        return volver(str(e))
    if not cambios:
        return RedirectResponse(f"/fuentes/{nombre}/editar?msg=sin_cambios#gobernanza", 303)
    try:
        with engine.begin() as conn:
            catalog.register_source(conn, nueva)
        pub = publicacion.publicar(engine, nueva)
        with engine.begin() as conn:
            catalog.agregar_nota(conn, f"estandarizado.{nombre}", "tratamiento",
                                 "Gobernanza actualizada: " + "; ".join(cambios) + ".", "Plataforma", automatica=True)
    except Exception as e:
        ruta.write_text(original, encoding="utf-8")        # si no se pudo publicar, la configuración no cambia
        with engine.begin() as conn:
            catalog.register_source(conn, spec)
        log.exception("no se pudo publicar %s con la nueva gobernanza", nombre)
        return volver(f"No se guardó: {e}" if isinstance(e, publicacion.SinSal)
                      else f"No se pudo publicar con esa gobernanza, así que no se guardó: {e}")
    if pub:
        threading.Thread(target=calidad_mintic.reevaluar, args=(engine, nueva, pub.nombres), daemon=True).start()
    return RedirectResponse(f"/fuentes/{nombre}/editar?msg=gobernanza#gobernanza", 303)


# ------------------------------------------------------------------- registros: archivo
def _recibir(archivo: UploadFile, nombre: str) -> tuple[Path, str, dict[str, Any], list[str]] | Any:
    """Guarda el archivo subido en una carpeta temporal y lee sus encabezados. Devuelve
    (ruta, formato, opciones, columnas) o un mensaje de error (str)."""
    formato = archivos.formato_de(archivo.filename)
    if formato is None:
        return "Formato no soportado. Sube un archivo CSV, Excel (.xlsx), JSON o Parquet."
    carpeta = _rutas()[1] / ".agregados"
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"{nombre}_{datetime.now(UTC):%Y%m%d%H%M%S%f}{Path(archivo.filename or '').suffix.lower()}"
    if not _guardar_subida(archivo, destino):
        return f"El archivo supera el máximo de {get_settings().max_subida_mb} MB."
    try:
        opciones = archivos.opciones_de(destino, formato)
        return destino, formato, opciones, archivos.columnas_de(destino, formato, opciones)
    except Exception as e:  # noqa: BLE001 — cualquier problema de lectura se explica en la página
        destino.unlink(missing_ok=True)
        return f"No se pudo leer el archivo ({type(e).__name__}: {str(e)[:200]}). Revisa que no esté dañado."


def _lanzar_con_archivo(request: Request, nombre: str, spec: SourceSpec, archivo: UploadFile, donde: str,
                        tipo: str):
    """Recibe un archivo, lo revisa y lanza su carga en segundo plano (`tipo`: agregado o complemento)."""
    _verificar_libre(nombre)
    recibido = _recibir(archivo, nombre)
    if isinstance(recibido, str):
        return _pagina(request, nombre, spec, error=recibido, donde=donde, status=400)
    ruta, formato, opciones, cols = recibido
    esquema = _esquema_y_orden(get_engine(), nombre)[0]
    try:
        if tipo == "complemento":
            nuevas = edicion.revisar_complemento(cols, esquema, spec.primary_key)
            detalle = f"Archivo: {archivo.filename}. Columnas nuevas: {', '.join(nuevas)}."
        else:
            faltan, sobran = edicion.revisar_registros(cols, esquema, spec.primary_key)
            detalle = f"Archivo: {archivo.filename}."
            if faltan:
                detalle += f" Columnas que el archivo no traía (quedan vacías): {', '.join(faltan)}."
            if sobran:
                detalle += f" Columnas nuevas que trajo: {', '.join(sobran)}."
    except EdicionError as e:
        ruta.unlink(missing_ok=True)
        return _pagina(request, nombre, spec, error=str(e), donde=donde, status=400)

    def trabajo(engine: Engine, fuente: SourceSpec) -> RunResult:
        try:
            registros = edicion.normalizar_llaves(archivos.leer_registros(ruta, formato, opciones), fuente.primary_key)
            extra = ""
            if tipo == "complemento":
                total, coinciden = edicion.contar_coincidencias(engine, fuente, registros)
                if not coinciden:
                    raise IngestionError("Ninguna fila del archivo coincide con la llave del dataset "
                                         f"({', '.join(fuente.primary_key)}): no se agregó nada. Revisa que la "
                                         "llave tenga el mismo formato en los dos archivos.")
                extra = f" {coinciden} de las {total} llaves del archivo coinciden con filas del dataset."
            return run_source(engine, fuente, records=registros, kind=tipo, detalle=detalle + extra)
        finally:
            ruta.unlink(missing_ok=True)

    if not tareas.lanzar(nombre, trabajo):
        ruta.unlink(missing_ok=True)
        raise HTTPException(409, "La fuente se está cargando; espera a que termine.")
    return RedirectResponse(f"/cargar/progreso/{nombre}", 303)


@router.post("/fuentes/{nombre}/registros/archivo")
def agregar_archivo(request: Request, nombre: str, archivo: UploadFile = File(...), _a: None = Depends(admin)):
    return _lanzar_con_archivo(request, nombre, _spec(nombre), archivo, "registros", "agregado")


@router.post("/fuentes/{nombre}/complementar")
def complementar(request: Request, nombre: str, archivo: UploadFile = File(...), _a: None = Depends(admin)):
    spec = _spec(nombre)
    _, _, _, duenio = _esquema_y_orden(get_engine(), nombre)
    if duenio == "dbt":
        return _pagina(request, nombre, spec, status=400, donde="complemento",
                       error="Las columnas de este dataset las define un modelo de dbt: edítalas allí.")
    return _lanzar_con_archivo(request, nombre, spec, archivo, "complemento", "complemento")


# -------------------------------------------------------------------- registros: API
@router.post("/fuentes/{nombre}/registros/mas")
def traer_mas(request: Request, nombre: str, tope: int = Form(...), _a: None = Depends(admin)):
    spec = _spec(nombre)
    _verificar_libre(nombre)
    try:
        edicion.subir_tope(get_settings().sources_dir / f"{nombre}.yml", spec, tope)
    except EdicionError as e:
        return _pagina(request, nombre, spec, error=str(e), donde="mas", status=400)
    tareas.lanzar(nombre)
    return RedirectResponse(f"/cargar/progreso/{nombre}", 303)


# ----------------------------------------------------------------- registros: a mano
def _campos_fila(spec: SourceSpec, esquema: dict[str, str], orden: list[str]) -> list[dict[str, Any]]:
    excluidas = set(spec.exclude_columns)
    obligatorias = {*spec.primary_key, *spec.contract.required_columns}
    ordenadas = [*[c for c in orden if c in esquema], *sorted(c for c in esquema if c not in orden)]
    return [{"origen": c, "tipo": esquema[c], "ayuda": AYUDA_TIPO.get(esquema[c], "texto"),
             "obligatoria": c in obligatorias, "es_llave": c in spec.primary_key,
             "descripcion": spec.metadata.column_descriptions.get(c, "")}
            for c in ordenadas if c not in excluidas and esquema[c] != "object"]


def _pagina_filas(request: Request, nombre: str, spec: SourceSpec, *, valores: dict[str, str] | None = None,
                  error: str | None = None, status: int = 200):
    esquema, orden, _, _ = _esquema_y_orden(get_engine(), nombre)
    return render(request, "filas.html", status, seccion="salud", con_sesion=hay_sesion(request), spec=spec,
                  campos=_campos_fila(spec, esquema, orden), valores=valores or {}, error=error)


@router.get("/fuentes/{nombre}/filas")
def filas(request: Request, nombre: str, _a: None = Depends(admin)):
    return _pagina_filas(request, nombre, _spec(nombre))


@router.post("/fuentes/{nombre}/filas")
async def agregar_fila(request: Request, nombre: str, _a: None = Depends(admin)):
    spec = _spec(nombre)
    _verificar_libre(nombre)
    formulario = await request.form()
    esquema, orden, _, _ = _esquema_y_orden(get_engine(), nombre)
    campos = _campos_fila(spec, esquema, orden)
    valores = {c["origen"]: str(formulario.get(f"v__{c['origen']}") or "") for c in campos}
    try:
        registro = edicion.convertir_fila(valores, esquema, [c["origen"] for c in campos],
                                          [c["origen"] for c in campos if c["obligatoria"]])
    except EdicionError as e:
        return _pagina_filas(request, nombre, spec, valores=valores, error=str(e), status=400)
    registro = edicion.normalizar_llaves([registro], spec.primary_key)[0]
    tareas.lanzar(nombre, lambda engine, fuente: run_source(
        engine, fuente, records=[registro], kind="agregado", detalle="Fila escrita a mano en el formulario."))
    return RedirectResponse(f"/cargar/progreso/{nombre}", 303)
