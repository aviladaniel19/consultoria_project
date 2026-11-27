"""Publicación automática de la capa estandarizada.

Después de cada carga construye `estandarizado.<fuente>` a partir de la capa de origen:
tipos según el esquema inferido, nombres de columna limpios (minúsculas, sin tildes ni
espacios), sin duplicados por llave y sin las cargas en cuarentena. Así una fuente nueva
aparece en el catálogo, la API, el explorador y el servidor MCP sin escribir SQL.

Si un modelo dbt curado construye esa tabla (meta.construcciones.construida_por = 'dbt'),
la publicación automática no la toca.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

from psycopg import sql
from sqlalchemy import Engine, text

from .registry.models import SourceSpec
from .storage import catalog

CAPA = "estandarizado"
APROBADAS = ("success", "success_with_warnings")
METADATOS = ("cargado_en", "id_carga")   # columnas que agrega la plataforma


@dataclass
class Publicacion:
    tabla: str
    filas: int
    columnas: int
    nombres: dict[str, str] = field(default_factory=dict)   # columna en la fuente -> columna publicada


def nombre_columna(original: str, usados: set[str]) -> str:
    """'Fecha de Publicación' -> 'fecha_de_publicacion'. Evita repetidos y nombres inválidos."""
    s = unicodedata.normalize("NFKD", str(original))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_") or "columna"
    if s[0].isdigit():
        s = f"c_{s}"
    s, base, i = s[:63], s[:58], 2
    while s in usados:
        s, i = f"{base}_{i}", i + 1
    usados.add(s)
    return s


class SinSal(ValueError):
    """Hay columnas para seudonimizar y no está configurada PLATAFORMA_SAL_SEUDONIMOS."""


def _sal() -> str:
    from .config import get_settings

    sal = get_settings().sal_seudonimos
    if sal is None or not sal.get_secret_value().strip():
        raise SinSal("Hay columnas marcadas para seudonimizar y falta la clave PLATAFORMA_SAL_SEUDONIMOS en el "
                     "archivo .env. Sin ella no se publican esos datos: agrégala y vuelve a publicar.")
    return sal.get_secret_value()


def _expresion(clave: str, tipo: str, tratamiento: str = "publicar") -> sql.Composable:
    campo = sql.SQL("rec ->> {}").format(sql.Literal(clave))
    if tratamiento == "seudonimizar":
        # código estable: sirve para cruzar tablas, no es anonimización (otra copia del dato, o quien pueda
        # cargar filas, permite asociar código y valor). La clave no va en la sentencia, que PostgreSQL escribe
        # en su log si falla: `publicar` la pasa como parámetro a una variable de la transacción.
        return sql.SQL("left(encode(sha256(convert_to(current_setting('plataforma.sal') || ':' || btrim({}), "
                       "'UTF8')), 'hex'), 16)").format(campo)
    if tratamiento == "enmascarar":
        return sql.SQL("CASE WHEN {c} IS NULL THEN NULL WHEN length(btrim({c})) <= 4 THEN '***' "
                       "ELSE '***' || right(btrim({c}), 3) END").format(c=campo)
    funcion = {"numeric": "a_numero", "datetime": "a_fecha", "boolean": "a_booleano"}.get(tipo)
    if funcion:
        return sql.SQL("meta.{}({})").format(sql.Identifier(funcion), campo)
    if tipo == "object":
        return sql.SQL("rec -> {}").format(sql.Literal(clave))
    return campo


def _seleccion(spec: SourceSpec) -> sql.Composable:
    """Registros vigentes de la capa de origen, solo de cargas aprobadas.

    Hay tres tipos de carga (meta.runs.kind): la fuente ('carga'), registros que se suman
    ('agregado') y columnas nuevas unidas por la llave ('complemento'). Devuelve siempre
    las columnas rec, _loaded_at, _id y _run_id.
    """
    origen = sql.SQL("origen.{}").format(sql.Identifier(spec.origen_table))
    aprobadas = sql.SQL("""
        SELECT b._record AS rec, b._loaded_at, b._id, b._run_id, r.kind
        FROM {origen} b JOIN meta.runs r ON r.run_id = b._run_id
        WHERE r.status IN ('success', 'success_with_warnings')""").format(origen=origen)
    filas = sql.SQL("SELECT * FROM ({aprobadas}) a WHERE a.kind <> 'complemento'").format(aprobadas=aprobadas)
    if spec.primary_key:
        # la carga más reciente gana cuando la llave se repite (también entre la fuente y lo agregado)
        llave = sql.SQL(", ").join(sql.SQL("rec ->> {}").format(sql.Literal(k)) for k in spec.primary_key)
        base = sql.SQL("""
            SELECT rec, _loaded_at, _id, _run_id FROM (
                SELECT f.*, row_number() OVER (PARTITION BY {llave} ORDER BY _loaded_at DESC, _id DESC) AS _rn
                FROM ({filas}) f
            ) v WHERE _rn = 1""").format(llave=llave, filas=filas)
        # columnas que llegaron aparte: se unen a cada fila por la llave, sin pisar las que ya tenía
        claves_sql = [sql.SQL("rec ->> {}").format(sql.Literal(k)) for k in spec.primary_key]
        columnas_llave = sql.SQL(", ").join(sql.SQL("{} AS {}").format(c, sql.Identifier(f"_k{i}"))
                                            for i, c in enumerate(claves_sql))
        agrupar = sql.SQL(", ").join(sql.SQL(str(i + 1)) for i in range(len(claves_sql)))
        sin_llave = sql.SQL("ARRAY[{}]::text[]").format(sql.SQL(", ").join(sql.Literal(k) for k in spec.primary_key))
        union = sql.SQL(" AND ").join(sql.SQL("({} = e.{})").format(c, sql.Identifier(f"_k{i}"))
                                      for i, c in enumerate(claves_sql))
        return sql.SQL("""
            WITH base AS ({base}),
                 extra AS (
                    SELECT {columnas_llave}, meta.jsonb_merge(rec - {sin_llave} ORDER BY _loaded_at, _id) AS extra
                    FROM ({aprobadas}) c WHERE c.kind = 'complemento'
                    GROUP BY {agrupar})
            SELECT b.rec || coalesce(e.extra, '{{}}'::jsonb) AS rec, b._loaded_at, b._id, b._run_id
            FROM base b LEFT JOIN extra e ON {union}""").format(
            base=base, columnas_llave=columnas_llave, sin_llave=sin_llave, aprobadas=aprobadas,
            agrupar=agrupar, union=union)
    if spec.incremental:
        return filas                          # cada carga trae solo lo nuevo: se acumulan
    # sin llave ni cursor, cada carga de la fuente es una foto completa: vale solo la última aprobada.
    # Lo agregado después (otro archivo, filas a mano) se suma y no se pierde al volver a leer la fuente.
    return sql.SQL("""
        SELECT rec, _loaded_at, _id, _run_id FROM ({filas}) a
        WHERE a.kind = 'agregado'
           OR a._run_id = (SELECT run_id FROM meta.runs
                           WHERE source_name = {fuente} AND status IN ('success', 'success_with_warnings')
                             AND records_loaded > 0 AND kind = 'carga'
                           ORDER BY started_at DESC LIMIT 1)""").format(
        filas=filas, fuente=sql.Literal(spec.name))


def orden_columnas(conn, tabla: str) -> list[str]:
    """Orden de las columnas de la fuente (nombres en la fuente), incluidas las que se quitaron del
    dataset. Así el orden se conserva cuando una carga posterior trae las columnas en otro orden o
    solo algunas, y una columna que se vuelve a incluir regresa a su lugar."""
    fila = conn.execute(text("SELECT orden, columnas FROM meta.construcciones WHERE tabla = :t"),
                        {"t": tabla}).first()
    if fila is None:
        return []
    if fila.orden:
        return list(fila.orden)
    if not fila.columnas:                 # datasets publicados antes de guardar el orden: se deduce de la tabla
        return []
    esquema, _, nombre = tabla.partition(".")
    publicadas = [r[0] for r in conn.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = :s AND table_name = :n "
        "ORDER BY ordinal_position"), {"s": esquema, "n": nombre})]
    inversa = {v: k for k, v in fila.columnas.items()}
    return [inversa[c] for c in publicadas if c in inversa]


def publicar(engine: Engine, spec: SourceSpec, orden: Sequence[str] = ()) -> Publicacion | None:
    """Reconstruye la tabla estandarizada de la fuente. Devuelve None si no aplica: sin datos
    todavía o porque un modelo dbt se encarga de ella. `orden` conserva el orden original de las
    columnas (jsonb no lo guarda)."""
    tabla = f"{CAPA}.{spec.name}"
    if not spec.enabled:          # una fuente retirada no vuelve a publicarse, ni con «Actualizar datos»
        return None
    with engine.begin() as conn:
        duenio = conn.execute(text("SELECT construida_por FROM meta.construcciones WHERE tabla = :t"),
                              {"t": tabla}).scalar()
        if duenio == "dbt":
            return None
        esquema = catalog.latest_schema(conn, spec.name)
        if esquema is None:
            return None
        tipos = esquema[1]
        # orden estable: primero el que ya tenía la fuente, luego el de esta carga, luego las demás
        preferido = list(dict.fromkeys([*orden_columnas(conn, tabla), *orden]))
        todas = [c for c in preferido if c in tipos] + sorted(c for c in tipos if c not in preferido)
        claves = [c for c in todas if c not in set(spec.exclude_columns)]
        if not claves:
            raise ValueError("no queda ninguna columna para publicar: se quitaron todas")

        usados = set(METADATOS)
        nombres = {c: nombre_columna(spec.column_names.get(c) or c, usados) for c in claves}
        gobierno = spec.governance
        columnas = [sql.SQL("{} AS {}").format(_expresion(c, tipos[c], gobierno.tratamiento(c)),
                                               sql.Identifier(nombres[c])) for c in claves]
        columnas += [sql.SQL("_loaded_at AS cargado_en"), sql.SQL("_run_id AS id_carga")]

        nueva = sql.Identifier(f"_nueva_{spec.name}"[:63])
        destino = sql.Identifier(spec.name)
        titulo = spec.title or spec.name.replace("_", " ").capitalize()
        # cursor del driver con composición de psycopg: claves y textos van escapados como literales
        cur = conn.connection.driver_connection.cursor()
        if any(gobierno.tratamiento(c) == "seudonimizar" for c in claves):
            cur.execute("SELECT set_config('plataforma.sal', %s, true)", (_sal(),))
        cur.execute(sql.SQL("DROP TABLE IF EXISTS {}.{}").format(sql.Identifier(CAPA), nueva))
        cur.execute(sql.SQL("CREATE TABLE {}.{} AS SELECT {} FROM ({}) s").format(
            sql.Identifier(CAPA), nueva, sql.SQL(", ").join(columnas), _seleccion(spec)))
        filas = cur.rowcount                  # CREATE TABLE AS informa las filas: sin un count(*) aparte
        # Todo lo que se puede hacer sobre la tabla nueva va antes de tocar la publicada: el DROP
        # toma un bloqueo exclusivo que dura hasta el commit, y así ese tramo queda en lo mínimo.
        cur.execute(sql.SQL("COMMENT ON TABLE {}.{} IS {}").format(
            sql.Identifier(CAPA), nueva, sql.Literal(f"{titulo}\n{spec.description}")))
        descripciones = spec.metadata.column_descriptions
        comentarios = {}
        avisos = {"seudonimizar": "Dato personal seudonimizado: cada valor es un código estable. No es anonimización.",
                  "enmascarar": "Dato personal enmascarado: solo se ven los últimos 3 caracteres."}
        for c in claves:
            original = f"Nombre original en la fuente: {c}" if nombres[c] != c else ""
            partes = ((descripciones.get(c) or "").strip(), avisos.get(gobierno.tratamiento(c), ""), original)
            if texto := " ".join(p for p in partes if p):
                comentarios[nombres[c]] = texto
        comentarios |= {"cargado_en": "Momento en que la plataforma cargó el registro.",
                        "id_carga": "Carga que trajo el registro (trazabilidad)."}
        for columna, comentario in comentarios.items():
            cur.execute(sql.SQL("COMMENT ON COLUMN {}.{}.{} IS {}").format(
                sql.Identifier(CAPA), nueva, sql.Identifier(columna), sql.Literal(comentario)))
        cur.execute(sql.SQL("DROP TABLE IF EXISTS {}.{}").format(sql.Identifier(CAPA), destino))
        cur.execute(sql.SQL("ALTER TABLE {}.{} RENAME TO {}").format(sql.Identifier(CAPA), nueva, destino))
        conn.execute(text("""
            INSERT INTO meta.construcciones (tabla, construida_en, construida_por, filas, columnas, orden)
            VALUES (:t, now(), 'plataforma', :f, CAST(:c AS jsonb), CAST(:o AS text[]))
            ON CONFLICT (tabla) DO UPDATE SET construida_en = excluded.construida_en,
                construida_por = 'plataforma', filas = excluded.filas, columnas = excluded.columnas,
                orden = excluded.orden
        """), {"t": tabla, "f": filas, "c": json.dumps(nombres, ensure_ascii=False), "o": todas})
    return Publicacion(tabla=tabla, filas=filas, columnas=len(claves), nombres=nombres)


def despublicar(engine: Engine, nombre: str) -> None:
    """Elimina la tabla estandarizada de una fuente, solo si la creó la publicación automática."""
    tabla = f"{CAPA}.{nombre}"
    with engine.begin() as conn:
        duenio = conn.execute(text("SELECT construida_por FROM meta.construcciones WHERE tabla = :t"),
                              {"t": tabla}).scalar()
        if duenio == "plataforma":
            conn.connection.driver_connection.execute(
                sql.SQL("DROP TABLE IF EXISTS {}.{}").format(sql.Identifier(CAPA), sql.Identifier(nombre)))
            conn.execute(text("DELETE FROM meta.construcciones WHERE tabla = :t"), {"t": tabla})
