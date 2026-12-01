"""Derechos del titular (Ley 1581 de 2012, art. 8): encontrar, corregir y suprimir los datos de una persona.

La Política de Privacidad promete que quien administra la plataforma puede atender estas solicitudes. Esto es lo que lo
hace posible. Solo toca lo que la plataforma sabe de una persona: su cuenta, el autor de las notas de la bitácora y los
datos de contacto de las fuentes (responsable, custodio y correo). El registro de aceptaciones no se toca: es la prueba
de la autorización (ver `PRUEBAS_ANIOS`); queda con el número de la cuenta, sin su correo.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import Connection, text

from . import edicion
from .storage import catalog

RETIRADO = "Autor retirado"
MINIMO = 4      # con menos letras una búsqueda alcanza a personas que no se pidieron


class BusquedaMuyCorta(ValueError):
    pass


@dataclass
class Coincidencias:
    notas_autor: list[dict[str, Any]] = field(default_factory=list)     # el nombre figura como autor
    notas_texto: list[dict[str, Any]] = field(default_factory=list)     # el nombre aparece escrito dentro de una nota
    fuentes: list[dict[str, Any]] = field(default_factory=list)         # {fuente, campos: [owner, steward, contact_email]}
    cuentas: list[dict[str, Any]] = field(default_factory=list)         # el nombre o el correo están en una cuenta
    cuentas_a_borrar: list[dict[str, Any]] = field(default_factory=list)  # solo las de correo idéntico al texto

    def vacia(self) -> bool:
        return not (self.notas_autor or self.notas_texto or self.fuentes or self.cuentas)


def _validar(texto: str) -> str:
    texto = texto.strip()
    if len(texto) < MINIMO:
        raise BusquedaMuyCorta(f"Escribe al menos {MINIMO} caracteres: una búsqueda más corta alcanza a otras personas.")
    return texto


def _contiene(valor: object, texto: str) -> bool:
    return isinstance(valor, str) and texto.lower() in valor.lower()


def _campos_de(datos: dict[str, Any]) -> dict[str, tuple[dict[str, Any], str]]:
    """Dónde guarda el YAML de una fuente los datos de contacto: {campo: (mapa que lo contiene, clave)}."""
    gob = datos.get("governance") if isinstance(datos.get("governance"), dict) else {}
    meta = datos.get("metadata") if isinstance(datos.get("metadata"), dict) else {}
    return {"owner": (datos, "owner"), "steward": (gob, "steward"), "contact_email": (meta, "contact_email")}


def _fuentes_con(carpeta: Path, texto: str) -> list[tuple[Path, list[str]]]:
    salida: list[tuple[Path, list[str]]] = []
    for ruta in sorted(carpeta.glob("*.yml")):
        if ruta.name.startswith("_"):          # la plantilla de ejemplo
            continue
        datos = yaml.safe_load(ruta.read_text(encoding="utf-8"))
        if not isinstance(datos, dict):
            continue
        campos = [c for c, (mapa, clave) in _campos_de(datos).items() if _contiene(mapa.get(clave), texto)]
        if campos:
            salida.append((ruta, campos))
    return salida


def buscar(conn: Connection, carpeta: Path, texto: str) -> Coincidencias:
    """Todo lo que la plataforma guarda donde aparece `texto` (un nombre, un correo)."""
    texto = _validar(texto)
    c = Coincidencias()
    filas = conn.execute(text("""
        SELECT id, tabla, categoria, autor, creada_en::text AS creada_en,
               position(lower(:q) in lower(autor)) > 0 AS en_autor
        FROM meta.bitacora
        WHERE NOT automatica AND (position(lower(:q) in lower(autor)) > 0 OR position(lower(:q) in lower(texto)) > 0)
        ORDER BY id
    """), {"q": texto}).mappings()
    for f in filas:
        (c.notas_autor if f["en_autor"] else c.notas_texto).append(dict(f))
    c.fuentes = [{"fuente": r.stem, "campos": campos} for r, campos in _fuentes_con(carpeta, texto)]
    c.cuentas = [dict(f) for f in conn.execute(text("""
        SELECT id, correo, nombre, rol, estado, creada_en::text AS creada_en
        FROM acceso.usuarios
        WHERE position(lower(:q) in lower(nombre)) > 0 OR position(lower(:q) in lower(correo)) > 0
        ORDER BY id
    """), {"q": texto}).mappings()]
    c.cuentas_a_borrar = [x for x in c.cuentas if x["correo"].lower() == texto.lower()]
    return c


def suprimir(conn: Connection, carpeta: Path, texto: str) -> Coincidencias:
    """Sustituye el nombre del autor por «Autor retirado» y quita el dato de contacto de las fuentes. Lo que aparezca
    escrito dentro del texto de una nota no se toca: lo revisa una persona. Quien llama hace el commit."""
    encontrado = buscar(conn, carpeta, texto)
    texto = _validar(texto)
    conn.execute(text("""
        UPDATE meta.bitacora SET autor = :r, editada_en = now()
        WHERE NOT automatica AND position(lower(:q) in lower(autor)) > 0
    """), {"r": RETIRADO, "q": texto})
    for f in encontrado.fuentes:
        ruta = carpeta / f"{f['fuente']}.yml"

        def quitar(datos: dict[str, Any]) -> None:
            for mapa, clave in _campos_de(datos).values():
                if _contiene(mapa.get(clave), texto):
                    del mapa[clave]

        catalog.register_source(conn, edicion.actualizar_yaml(ruta, quitar))
    for cuenta in encontrado.cuentas_a_borrar:     # el correo exacto: una coincidencia parcial puede ser otra persona
        if cuenta["rol"] == "superadmin" and cuenta["estado"] == "activa" and conn.execute(text(
                "SELECT count(*) FROM acceso.usuarios WHERE rol = 'superadmin' AND estado = 'activa'")).scalar_one() <= 1:
            raise ValueError("Es el único superadministrador activo: crea otro antes de borrar esta cuenta.")
        conn.execute(text("DELETE FROM acceso.usuarios WHERE id = :i"), {"i": cuenta["id"]})
        conn.execute(text("INSERT INTO acceso.auditoria (accion, objetivo_id, detalle) "
                          "VALUES ('suprimir_titular', :i, 'cuenta borrada por solicitud del titular')"),
                     {"i": cuenta["id"]})
    return encontrado
