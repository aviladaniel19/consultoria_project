"""Gobernanza de datos: contrato ODCS, revisión de pendientes y linaje. Funciones puras, sin base de datos.

- `contrato_odcs` describe un dataset con el Open Data Contract Standard v3.2.0 (Bitol, Linux Foundation):
  esquema, llave, reglas de calidad, roles, clasificación y frecuencia de actualización. Sirve para
  compartir el acuerdo sobre el dataset con otras herramientas (DataHub, OpenMetadata, datacontract-cli).
- `pendientes` lista lo que le falta a una fuente para cumplir el modelo de gobernanza (docs/gobernanza.md).
- `linaje` arma de dónde viene y a dónde va una tabla, con el manifiesto de dbt si existe.
"""
from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .registry.models import CLASIFICACIONES, SourceSpec

ODCS_VERSION = "v3.2.0"
# días que pueden pasar entre cargas según la frecuencia declarada en los metadatos (con un margen)
FRECUENCIAS = {"diaria": 2, "semanal": 9, "quincenal": 18, "mensual": 35, "bimestral": 66, "trimestral": 98,
               "semestral": 190, "anual": 380}
TIPOS_ODCS = {"integer": "integer", "bigint": "integer", "smallint": "integer", "numeric": "number",
              "double precision": "number", "real": "number", "boolean": "boolean", "date": "date",
              "jsonb": "object", "json": "object"}


def _sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower().strip()


def dias_frecuencia(frecuencia: str | None) -> int | None:
    return FRECUENCIAS.get(_sin_tildes(frecuencia or ""))


def tipo_odcs(tipo_pg: str) -> str:
    if tipo_pg.startswith("timestamp"):
        return "timestamp"
    return TIPOS_ODCS.get(tipo_pg, "string")


# ------------------------------------------------------------------------- contrato
def _calidad(check: Any) -> dict[str, Any]:
    """Una regla del contrato de la plataforma como regla de calidad ODCS."""
    severidad = "error" if check.severity == "error" else "warning"
    tolerancia = round(check.max_failure_rate * 100, 4)
    base = {"severity": severidad, "unit": "percent"}
    if check.rule == "not_null":
        return {**base, "type": "library", "metric": "nullValues", "dimension": "completeness",
                "mustBeLessOrEqualTo": tolerancia, "description": "Sin vacíos"}
    if check.rule == "unique":
        return {**base, "type": "library", "metric": "duplicateValues", "dimension": "uniqueness",
                "mustBeLessOrEqualTo": tolerancia, "description": "Sin repetidos"}
    if check.rule == "in_set":
        return {**base, "type": "library", "metric": "invalidValues", "dimension": "conformity",
                "arguments": {"validValues": list(check.values or [])}, "mustBeLessOrEqualTo": tolerancia,
                "description": "Solo los valores permitidos"}
    if check.rule == "regex":
        return {**base, "type": "library", "metric": "invalidValues", "dimension": "conformity",
                "arguments": {"pattern": check.pattern}, "mustBeLessOrEqualTo": tolerancia,
                "description": "Cumple el patrón"}
    if check.rule == "non_negative":
        texto = "No hay valores negativos"
    else:
        texto = f"Valores entre {check.min if check.min is not None else '-∞'} y {check.max if check.max is not None else '∞'}"
    return {"type": "text", "severity": severidad, "dimension": "accuracy",
            "description": f"{texto} (se tolera hasta {tolerancia} % de filas que no cumplan)"}


def contrato_odcs(spec: SourceSpec, columnas: Iterable[Mapping[str, Any]], nombres: Mapping[str, str],
                  creado: datetime | None = None, *, aplica: bool = True) -> dict[str, Any]:
    """Contrato ODCS v3.2.0 del dataset publicado de una fuente.

    `columnas` son las de la tabla publicada (name, type, description); `nombres`, columna en la fuente ->
    columna publicada. Las reglas y las políticas se escriben con su nombre publicado."""
    g = spec.governance
    publicada = {o: p for o, p in nombres.items()}
    origen = {p: o for o, p in nombres.items()}
    llave = [publicada.get(k, k) for k in spec.primary_key]
    obligatorias = {publicada.get(c, c) for c in spec.contract.required_columns}
    reglas: dict[str, list[dict[str, Any]]] = {}
    for ch in spec.contract.checks:
        reglas.setdefault(publicada.get(ch.column, ch.column), []).append(_calidad(ch))

    propiedades = []
    for c in columnas:
        nombre = c["name"]
        p: dict[str, Any] = {"name": nombre, "physicalName": nombre, "physicalType": c["type"],
                             "logicalType": tipo_odcs(c["type"])}
        if c.get("description"):
            p["description"] = c["description"]
        if nombre in llave:
            p["primaryKey"] = True
            p["primaryKeyPosition"] = llave.index(nombre) + 1
        if nombre in obligatorias or nombre in llave:
            p["required"] = True
        politica = g.columns.get(origen.get(nombre, nombre))
        if politica:
            p["classification"] = politica.classification
            if aplica and politica.treatment != "publicar":
                p["transformLogic"] = politica.treatment
                p["transformDescription"] = ("Código estable derivado del valor original con una clave secreta; no es anonimización" if politica.treatment
                                             == "seudonimizar" else "Solo se publican los últimos 3 caracteres")
        if origen.get(nombre, nombre) != nombre:
            p["transformSourceObjects"] = [f"origen.{spec.name}.{origen[nombre]}"]
        if nombre in reglas:
            p["quality"] = reglas[nombre]
        propiedades.append(p)

    descripcion: dict[str, Any] = {"usage": spec.description}
    if g.purpose:
        descripcion["purpose"] = g.purpose
    if g.legal_basis:
        descripcion["limitations"] = f"Base legal del tratamiento: {g.legal_basis}"
    personalizadas = [{"property": "clasificacionLey1712", "value": CLASIFICACIONES[g.classification]}]
    if spec.metadata.license:
        personalizadas.append({"property": "licencia", "value": spec.metadata.license})
    if g.retention_months:
        personalizadas.append({"property": "retencionMeses", "value": g.retention_months})

    contrato: dict[str, Any] = {
        "apiVersion": ODCS_VERSION, "kind": "DataContract", "id": f"plataforma-datos:{spec.name}",
        "name": spec.title or spec.name, "version": "1.0.0", "status": "active" if spec.enabled else "retired",
        "domain": spec.metadata.category or "sin categoría", "tags": list(spec.tags), "description": descripcion,
        "schema": [{"name": spec.name, "physicalName": f"estandarizado.{spec.name}", "logicalType": "object",
                    "physicalType": "table", "description": spec.description, "properties": propiedades}],
        "customProperties": personalizadas,
    }
    miembros = [{"username": u, "role": r} for u, r in ((spec.owner, "Responsable del dato"),
                                                          (g.steward, "Custodio técnico")) if u]
    if miembros:
        contrato["team"] = {"name": spec.metadata.publisher or "plataforma-datos", "members": miembros}
    if spec.metadata.contact_email:
        contrato["support"] = [{"channel": "correo", "url": f"mailto:{spec.metadata.contact_email}"}]
    if dias := dias_frecuencia(spec.metadata.update_frequency):
        contrato["slaProperties"] = [{"property": "frequency", "value": dias, "unit": "d",
                                      "description": f"Frecuencia declarada: {spec.metadata.update_frequency}"}]
    if creado:
        contrato["contractCreatedTs"] = creado.isoformat()
    return contrato


# ------------------------------------------------------------------------ pendientes
@dataclass
class Revision:
    fuente: str
    titulo: str
    pendientes: list[str] = field(default_factory=list)
    personales_expuestas: list[str] = field(default_factory=list)   # nombres publicados
    tratadas: list[str] = field(default_factory=list)               # nombres publicados
    con_responsable: bool = False
    con_licencia: bool = False
    con_finalidad: bool = False
    al_dia: bool | None = None                                      # None: sin frecuencia declarada o sin cargas
    clasificacion: str = "publica"

    @property
    def ok(self) -> bool:
        return not self.pendientes


def revisar(spec: SourceSpec, nombres: Mapping[str, str], detectadas: Iterable[str],
            ultima_carga: datetime | None, ahora: datetime, *, aplica: bool = True) -> Revision:
    """Qué le falta a la fuente. `detectadas` son las columnas publicadas que el motor MinTIC marcó con datos
    personales (ERR018); se consideran atendidas si la política las seudonimiza, enmascara o las justifica.
    `aplica` es False si la tabla la construye dbt: allí la política no cambia lo que se publica."""
    g = spec.governance
    origen = {p: o for o, p in nombres.items()}
    r = Revision(fuente=spec.name, titulo=spec.title or spec.name, clasificacion=g.classification,
                 con_responsable=bool(spec.owner), con_licencia=bool(spec.metadata.license),
                 con_finalidad=bool(g.purpose))
    declaradas = sorted(nombres.get(c, c) for c, p in g.columns.items()
                        if p.treatment != "publicar" and c not in spec.exclude_columns)
    r.tratadas = declaradas if aplica else []
    if not aplica and declaradas:
        detectadas = [*detectadas, *declaradas]
        r.pendientes.append("La tabla la construye dbt: el tratamiento declarado no se aplica. Hazlo en el modelo")
    justificadas = bool(g.purpose and g.legal_basis)
    for col in sorted(set(detectadas)):
        politica = g.columns.get(origen.get(col, col))
        if aplica and politica and politica.treatment != "publicar":
            continue
        if politica and politica.classification != "publico" and justificadas:
            continue
        r.personales_expuestas.append(col)
    if r.personales_expuestas:
        r.pendientes.append("Datos personales publicados sin tratamiento: " + ", ".join(r.personales_expuestas))
    if not r.con_responsable:
        r.pendientes.append("Sin responsable del dato")
    if not r.con_licencia:
        r.pendientes.append("Sin licencia de uso")
    if not r.con_finalidad:
        r.pendientes.append("Sin finalidad declarada")
    dias = dias_frecuencia(spec.metadata.update_frequency)
    if dias and ultima_carga:
        r.al_dia = (ahora - ultima_carga).days <= dias
        if not r.al_dia:
            r.pendientes.append(f"Desactualizada: la última carga fue hace {(ahora - ultima_carga).days} días "
                                f"(frecuencia {spec.metadata.update_frequency.lower()})")
    return r


# ---------------------------------------------------------------------------- linaje
def leer_manifiesto(ruta: Path) -> dict[str, Any] | None:
    """El manifiesto que deja dbt al compilar (transform/target/manifest.json); None si no hay o no se lee."""
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _relacion(nodo: Mapping[str, Any]) -> str:
    return f"{nodo.get('schema')}.{nodo.get('alias') or nodo.get('identifier') or nodo.get('name')}"


def aristas_dbt(manifiesto: Mapping[str, Any] | None) -> set[tuple[str, str]]:
    """(tabla de la que lee, tabla que construye) para cada modelo de dbt."""
    if not manifiesto:
        return set()
    nodos = {**manifiesto.get("sources", {}), **manifiesto.get("nodes", {})}
    aristas = set()
    for nodo in manifiesto.get("nodes", {}).values():
        if nodo.get("resource_type") != "model":
            continue
        for dep in (nodo.get("depends_on") or {}).get("nodes", []):
            if dep in nodos:
                aristas.add((_relacion(nodos[dep]), _relacion(nodo)))
    return aristas


def linaje(tabla: str, fuente: str | None, aristas: set[tuple[str, str]]) -> dict[str, list[str]]:
    """De dónde viene `tabla` y a dónde va, siguiendo las aristas hacia atrás y hacia adelante."""
    todas = set(aristas)
    if fuente:
        todas.add((f"origen.{fuente}", f"estandarizado.{fuente}"))

    def recorrer(inicio: str, adelante: bool) -> list[str]:
        vistos: list[str] = []
        pendientes = [inicio]
        while pendientes:
            actual = pendientes.pop(0)
            for a, b in sorted(todas):
                siguiente = b if adelante and a == actual else a if not adelante and b == actual else None
                if siguiente and siguiente not in vistos and siguiente != tabla:
                    vistos.append(siguiente)
                    pendientes.append(siguiente)
        return vistos

    return {"antes": list(reversed(recorrer(tabla, False))), "despues": recorrer(tabla, True)}
