"""Qué columnas no pueden dejar valores en el catálogo.

Un mínimo, un máximo o una mediana son valores reales: en una columna de cédulas son cédulas. De las columnas
protegidas solo se guardan y se muestran conteos. Se protege al guardar y otra vez al leer, porque los perfiles
de cargas anteriores pueden traer valores.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd
from sqlalchemy import Connection, text

from .quality.mintic import servicio as calidad_mintic
from .quality.mintic.reglas.pii import datos_personales, sospechosa_por_nombre
from .registry.models import SourceSpec

log = logging.getLogger(__name__)
VALORES = ("min_value", "max_value", "mean", "std", "p50")


def _declaradas(spec: SourceSpec) -> set[str]:
    con_politica = {c for c, p in spec.governance.columns.items()
                    if p.classification != "publico" or p.treatment != "publicar"}
    return con_politica | set(spec.primary_key) | set(spec.exclude_columns)


def protegidas_al_cargar(spec: SourceSpec, df: pd.DataFrame) -> set[str]:
    """Con política, llave, quitadas, detectadas o con nombre sospechoso. Si la detección falla, todas."""
    try:
        detectadas = {h.columna for h in datos_personales(df, calidad_mintic.metadatos_de(spec))}
    except Exception:
        log.exception("falló la detección de datos personales de %s: los perfiles quedan solo con conteos", spec.name)
        return set(df.columns)
    return _declaradas(spec) | {c for c in df.columns if str(c) in detectadas or sospechosa_por_nombre(c)}


def perfiles_visibles(conn: Connection, fuente: str, perfiles: Iterable[Mapping[str, Any]],
                      columna: str | None = None) -> list[dict[str, Any]]:
    """Los perfiles sin valores en las columnas protegidas. `columna` es para las filas que no la traen."""
    filas = [dict(p) for p in perfiles]
    if not filas:
        return filas
    guardado = conn.execute(text("SELECT spec FROM meta.sources WHERE name = :n"), {"n": fuente}).scalar()
    try:
        protegidas: set[str] | None = _declaradas(SourceSpec.model_validate(guardado))
    except ValueError:
        protegidas = None                        # configuración ilegible: se protegen todas
    if protegidas is not None:
        nombres = conn.execute(text("SELECT columnas FROM meta.construcciones WHERE tabla = :t"),
                               {"t": f"estandarizado.{fuente}"}).scalar() or {}
        origen = {p: o for o, p in nombres.items()}
        protegidas |= {origen.get(c, c) for c in calidad_mintic.columnas_con_datos_personales(conn, fuente)}
    for f in filas:
        c = f.get("column_name", columna)
        if protegidas is None or c in protegidas or sospechosa_por_nombre(c):
            f.update((v, None) for v in VALORES if v in f)
    return filas
