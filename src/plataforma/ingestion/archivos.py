"""Lectura de archivos subidos: formato, detección de CSV, muestras y registros completos.

Los usan la carga inicial y la edición de un dataset (agregar registros o columnas desde otro archivo),
y leen exactamente igual que la ingesta: NaN -> null y fechas -> ISO 8601, listo para JSONB.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from .file import READERS

EXTENSIONES = {".csv": "csv", ".txt": "csv", ".tsv": "csv", ".xlsx": "xlsx", ".json": "json", ".parquet": "parquet"}


def formato_de(nombre: str | None) -> str | None:
    """'datos.CSV' -> 'csv'; None si la extensión no se admite."""
    return EXTENSIONES.get(Path(nombre or "").suffix.lower())


def detectar_csv(ruta: Path) -> dict[str, str]:
    """Separador, codificación y separador decimal de un CSV, a partir de sus primeros 64 KB."""
    crudo = ruta.read_bytes()[:65536]
    if len(crudo) == 65536 and b"\n" in crudo:
        crudo = crudo[: crudo.rfind(b"\n") + 1]   # no cortar un carácter de varios bytes
    try:
        texto, codificacion = crudo.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        texto, codificacion = crudo.decode("latin-1"), "latin-1"
    try:
        sep = csv.Sniffer().sniff(texto, delimiters=",;\t|").delimiter
    except csv.Error:
        sep = ","
    opciones = {"sep": sep, "encoding": codificacion}
    if sep == ";" and re.search(r"\d,\d", texto):
        opciones["decimal"] = ","             # típico de Excel con configuración regional de Colombia
    return opciones


def opciones_de(ruta: Path, formato: str) -> dict[str, Any]:
    """Opciones de lectura de un archivo recién subido: las detectadas en CSV; ninguna en los demás."""
    return detectar_csv(ruta) if formato == "csv" else {}


def leer_muestra(ruta: Path, formato: str, opciones: dict[str, Any], filas: int = 200) -> list[dict[str, Any]]:
    kwargs = dict(opciones)
    if formato == "csv":
        kwargs["nrows"] = filas
    df = READERS[formato](ruta, **kwargs).head(filas)
    return json.loads(df.to_json(orient="records", date_format="iso", force_ascii=False))


def columnas_de(ruta: Path, formato: str, opciones: dict[str, Any]) -> list[str]:
    """Encabezados del archivo, sin leer sus filas (basta una para que pandas los resuelva)."""
    kwargs = dict(opciones)
    if formato == "csv":
        kwargs["nrows"] = 1
    return [str(c) for c in READERS[formato](ruta, **kwargs).columns]


def leer_registros(ruta: Path, formato: str, opciones: dict[str, Any]) -> list[dict[str, Any]]:
    """Todas las filas del archivo como registros."""
    df = READERS[formato](ruta, **opciones)
    return json.loads(df.to_json(orient="records", date_format="iso", force_ascii=False))
