"""Edición de un dataset ya cargado: columnas y registros.

- Columnas: quitar o volver a incluir (solo cambia lo que se publica; el dato original sigue en
  `origen`), renombrar, describir y agregar columnas desde otro archivo (unidas por la llave).
- Registros: agregar un archivo con la misma estructura o escribir filas a mano.

La configuración vive en el YAML de la fuente (`exclude_columns`, `column_names`,
`metadata.column_descriptions`). Aquí están las reglas y las validaciones; las rutas web las usan.
"""
from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from pydantic import ValidationError
from sqlalchemy import Engine, text

from .publicacion import METADATOS, nombre_columna
from .registry.loader import RegistryError, load_file
from .registry.models import Governance, SourceSpec
from .storage.db import quote_ident

COINCIDENCIA_MINIMA = 0.5       # parte de las columnas actuales que debe traer un archivo para sumarse
MAX_DESCRIPCION = 300
TIPOS_LEGIBLES = {"numeric": "número", "datetime": "fecha", "text": "texto", "boolean": "sí/no",
                  "object": "objeto JSON", "unknown": "sin datos"}


class EdicionError(ValueError):
    """Algo que el usuario puede corregir; el mensaje se muestra tal cual."""


# ============================================================================= YAML
def actualizar_yaml(ruta: Path, cambiar: Callable[[dict[str, Any]], None]) -> SourceSpec:
    """Aplica `cambiar` al YAML de la fuente y lo guarda, validado, sin dejarlo a medias.

    Los `${VARIABLE}` se conservan (no se interpolan al editar). Se mantienen los comentarios del
    encabezado; los comentarios que estén dentro del cuerpo se pierden al reescribir el archivo.
    """
    original = ruta.read_text(encoding="utf-8")
    encabezado: list[str] = []
    for linea in original.splitlines(keepends=True):
        if linea.startswith("#") or not linea.strip():
            encabezado.append(linea)
        else:
            break
    datos = yaml.safe_load(original)
    if not isinstance(datos, dict):
        raise EdicionError(f"{ruta.name}: el YAML no es un mapa")
    cambiar(datos)
    nuevo = "".join(encabezado) + yaml.safe_dump(datos, sort_keys=False, allow_unicode=True)
    with tempfile.TemporaryDirectory() as tmp:           # valida con el mismo cargador que usa la ingesta
        prueba = Path(tmp) / ruta.name
        prueba.write_text(nuevo, encoding="utf-8")
        try:
            load_file(prueba)
        except RegistryError as e:
            raise EdicionError(f"El cambio dejaría la configuración inválida: {e}") from None
    temporal = ruta.with_name(ruta.name + ".tmp")        # no termina en .yml: el registro no lo lee
    temporal.write_text(nuevo, encoding="utf-8")
    os.replace(temporal, ruta)
    return load_file(ruta)


# ========================================================================== columnas
@dataclass(frozen=True)
class ColumnaEdicion:
    origen: str                 # nombre en la fuente
    tipo: str
    incluida: bool
    publicada: str              # nombre con que se publica (o se publicaría)
    descripcion: str
    es_llave: bool
    es_obligatoria: bool
    personal: bool = False      # la marcó la evaluación de MinTIC (ERR018)


@dataclass
class CambiosColumnas:
    quitadas: list[str] = field(default_factory=list)
    incluidas: list[str] = field(default_factory=list)
    renombradas: list[tuple[str, str]] = field(default_factory=list)
    descritas: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.quitadas or self.incluidas or self.renombradas or self.descritas)

    def texto(self) -> str:
        partes = []
        if self.quitadas:
            partes.append("Columnas quitadas del dataset: " + ", ".join(self.quitadas) + ".")
        if self.incluidas:
            partes.append("Columnas incluidas de nuevo: " + ", ".join(self.incluidas) + ".")
        if self.renombradas:
            partes.append("Columnas renombradas: " + ", ".join(f"{a} → {b}" for a, b in self.renombradas) + ".")
        if self.descritas:
            partes.append("Descripción actualizada en: " + ", ".join(self.descritas) + ".")
        return " ".join(partes)


def columnas_de_edicion(spec: SourceSpec, esquema: Mapping[str, str], orden_publicado: Sequence[str],
                        publicadas: Mapping[str, str], personales: Iterable[str] = ()) -> list[ColumnaEdicion]:
    """Columnas que se pueden editar: las de la fuente, primero las publicadas (en su orden) y
    luego las quitadas. `publicadas` es columna en la fuente -> columna publicada; `personales`, las
    columnas (ya publicadas) que la evaluación de MinTIC marcó con datos personales."""
    excluidas = set(spec.exclude_columns)
    personales = set(personales)
    orden = [*[c for c in orden_publicado if c in esquema], *sorted(c for c in esquema if c not in orden_publicado)]
    llave, obligatorias = set(spec.primary_key), set(spec.contract.required_columns)
    salida = []
    for c in orden:
        publicada = publicadas.get(c) or spec.column_names.get(c) or nombre_columna(c, set())
        salida.append(ColumnaEdicion(
            origen=c, tipo=TIPOS_LEGIBLES.get(esquema[c], esquema[c]), incluida=c not in excluidas,
            publicada=publicada, descripcion=spec.metadata.column_descriptions.get(c, ""),
            es_llave=c in llave, es_obligatoria=c in obligatorias, personal=publicada in personales))
    return salida


def aplicar_columnas(ruta: Path, spec: SourceSpec, todas: Sequence[str], incluir: Iterable[str],
                     nombres: Mapping[str, str], descripciones: Mapping[str, str],
                     validas: Iterable[str] | None = None) -> tuple[SourceSpec, CambiosColumnas]:
    """Guarda en el YAML qué columnas se publican, con qué nombre y con qué descripción.

    `todas` son las columnas de la fuente que mostraba el formulario; las que no estén en `incluir`
    se quitan. `validas` son las columnas que realmente tiene la fuente: una que no exista (un formulario
    viejo o alterado) se rechaza, en vez de ignorarse y dejar sin efecto lo que se pidió. Valida todo
    antes de escribir y devuelve la fuente actualizada y lo que cambió.
    """
    incluir = set(incluir)
    todas = list(todas)
    if validas is not None:
        desconocidas = [c for c in [*todas, *incluir] if c not in set(validas)]
        if desconocidas:
            raise EdicionError(f"La columna «{desconocidas[0]}» no existe en la fuente. Recarga la página y vuelve "
                               "a intentarlo: es posible que el formulario esté desactualizado.")
    excluir = [c for c in todas if c not in incluir]
    if faltantes := [k for k in spec.primary_key if k in excluir]:
        raise EdicionError("La llave no se puede quitar: " + ", ".join(faltantes) + ". Identifica cada fila del dataset.")
    if not [c for c in todas if c in incluir]:
        raise EdicionError("Deja al menos una columna en el dataset.")

    # nombres: se limpian igual que al cargar y no pueden repetirse ni pisar las columnas de la plataforma
    por_slug: dict[str, str] = {}
    sobreescritos: dict[str, str] = {}
    for c in (c for c in todas if c in incluir):
        pedido = (nombres.get(c) or "").strip()
        slug = nombre_columna(pedido or c, set())
        if slug in METADATOS:
            raise EdicionError(f"«{slug}» es un nombre reservado de la plataforma ({', '.join(METADATOS)}). "
                               "Elige otro para la columna «" + c + "».")
        if slug in por_slug:
            raise EdicionError(f"Dos columnas quedarían con el nombre «{slug}»: «{por_slug[slug]}» y «{c}».")
        por_slug[slug] = c
        if pedido and slug != nombre_columna(c, set()):
            sobreescritos[c] = pedido
    largas = [c for c, d in descripciones.items() if len(d.strip()) > MAX_DESCRIPCION]
    if largas:
        raise EdicionError(f"La descripción de «{largas[0]}» supera los {MAX_DESCRIPCION} caracteres.")

    cambios = CambiosColumnas()
    anteriores = set(spec.exclude_columns)
    cambios.quitadas = [c for c in excluir if c not in anteriores]
    cambios.incluidas = [c for c in todas if c in incluir and c in anteriores]
    cambios.renombradas = [(c, nombre) for c, nombre in sobreescritos.items()
                           if spec.column_names.get(c) != nombre]
    cambios.renombradas += [(c, nombre_columna(c, set())) for c in todas
                            if c in incluir and c in spec.column_names and c not in sobreescritos]
    viejas = spec.metadata.column_descriptions
    cambios.descritas = [c for c in todas if (descripciones.get(c) or "").strip() != viejas.get(c, "")]

    def cambiar(d: dict[str, Any]) -> None:
        resto = [c for c in d.get("exclude_columns", []) if c not in todas]    # lo que el formulario no mostraba
        d["exclude_columns"] = [*resto, *excluir]
        if not d["exclude_columns"]:
            del d["exclude_columns"]
        nombres_yaml = {c: n for c, n in (d.get("column_names") or {}).items() if c not in todas}
        nombres_yaml |= sobreescritos
        d["column_names"] = nombres_yaml
        if not nombres_yaml:
            del d["column_names"]
        meta = d.setdefault("metadata", {})
        textos = {c: v for c, v in (meta.get("column_descriptions") or {}).items() if c not in todas}
        textos |= {c: d_.strip() for c in todas if (d_ := descripciones.get(c) or "").strip()}
        meta["column_descriptions"] = textos
        if not textos:
            del meta["column_descriptions"]
        if not meta:
            del d["metadata"]

    return actualizar_yaml(ruta, cambiar), cambios


# ========================================================================= gobernanza
MAX_TEXTO_GOBIERNO = 500


def aplicar_gobernanza(ruta: Path, spec: SourceSpec, campos: Mapping[str, str],
                       politicas: Mapping[str, tuple[str, str]], validas: Iterable[str]) -> tuple[SourceSpec, list[str]]:
    """Guarda roles, finalidad, clasificación y la política de cada columna (naturaleza, tratamiento).

    `campos`: owner, steward, purpose, legal_basis, classification, retention_months (texto del formulario).
    `politicas`: columna en la fuente -> (naturaleza, tratamiento). Devuelve la fuente y lo que cambió."""
    validas = set(validas)
    if desconocidas := [c for c in politicas if c not in validas]:
        raise EdicionError(f"La columna «{desconocidas[0]}» no existe en la fuente. Recarga la página y vuelve a intentarlo.")
    texto = {k: (campos.get(k) or "").strip() for k in ("owner", "steward", "purpose", "legal_basis")}
    if largo := next((k for k, v in texto.items() if len(v) > MAX_TEXTO_GOBIERNO), None):
        raise EdicionError(f"El campo «{largo}» supera los {MAX_TEXTO_GOBIERNO} caracteres.")
    retencion = (campos.get("retention_months") or "").strip()
    if retencion and (not retencion.isdigit() or int(retencion) < 1):
        raise EdicionError("La retención debe ser un número entero de meses (1 o más), o quedar vacía.")
    nuevo: dict[str, Any] = {k: v for k, v in (("steward", texto["steward"]), ("purpose", texto["purpose"]),
                                                ("legal_basis", texto["legal_basis"])) if v}
    if (clasificacion := campos.get("classification") or "publica") != "publica":
        nuevo["classification"] = clasificacion
    if retencion:
        nuevo["retention_months"] = int(retencion)
    columnas = {c: {"classification": n, "treatment": tr} for c, (n, tr) in politicas.items()
                if (n, tr) != ("publico", "publicar")}
    # lo que el formulario no mostraba (p. ej. columnas quitadas del dataset) se conserva
    columnas = {**{c: p.model_dump() for c, p in spec.governance.columns.items() if c not in politicas}, **columnas}
    if columnas:
        nuevo["columns"] = columnas
    try:
        gobierno = Governance.model_validate(nuevo)
    except ValidationError as e:
        raise EdicionError(e.errors()[0]["msg"].removeprefix("Value error, ")) from None

    cambios = []
    if texto["owner"] != (spec.owner or ""):
        cambios.append(f"responsable del dato: {texto['owner'] or 'sin definir'}")
    viejo = spec.governance
    for clave, etiqueta in (("steward", "custodio"), ("purpose", "finalidad"), ("legal_basis", "base legal"),
                            ("classification", "clasificación"), ("retention_months", "retención")):
        if getattr(viejo, clave) != getattr(gobierno, clave):
            cambios.append(f"{etiqueta}: {getattr(gobierno, clave) or 'sin definir'}")
    for c in sorted(set(viejo.columns) | set(gobierno.columns)):
        antes, despues = viejo.columns.get(c), gobierno.columns.get(c)
        if (antes and antes.model_dump()) != (despues and despues.model_dump()):
            cambios.append(f"columna {c}: {despues.classification + ', ' + despues.treatment if despues else 'sin política'}")

    def cambiar(d: dict[str, Any]) -> None:
        if texto["owner"]:
            d["owner"] = texto["owner"]
        else:
            d.pop("owner", None)
        if nuevo:
            d["governance"] = nuevo
        else:
            d.pop("governance", None)

    return actualizar_yaml(ruta, cambiar), cambios


def subir_tope(ruta: Path, spec: SourceSpec, tope: int) -> SourceSpec:
    """Sube el máximo de registros que se traen de una API en cada carga."""
    if spec.type != "rest":
        raise EdicionError("Solo las fuentes de API tienen un máximo de registros por carga.")
    if spec.max_records is not None and tope <= spec.max_records:
        raise EdicionError(f"El nuevo máximo debe ser mayor que el actual ({spec.max_records:,}).".replace(",", "."))
    if tope > 5_000_000:
        raise EdicionError("El máximo no puede superar los 5.000.000 de registros por carga.")
    return actualizar_yaml(ruta, lambda d: d.__setitem__("max_records", tope))


# ============================================================ archivos para agregar
def revisar_registros(columnas_archivo: Sequence[str], esquema: Iterable[str],
                      llave: Sequence[str]) -> tuple[list[str], list[str]]:
    """Comprueba que un archivo tenga la misma estructura que el dataset para sumar sus filas.
    Devuelve (columnas que faltan en el archivo, columnas nuevas que trae)."""
    esquema = list(esquema)
    archivo = set(columnas_archivo)
    if sin_llave := [k for k in llave if k not in archivo]:
        raise EdicionError("El archivo no trae la llave del dataset: " + ", ".join(sin_llave) + ".")
    coinciden = archivo & set(esquema)
    if not esquema or len(coinciden) / len(esquema) < COINCIDENCIA_MINIMA:
        raise EdicionError(
            f"El archivo no parece tener la misma estructura: coinciden {len(coinciden)} de las {len(esquema)} "
            "columnas del dataset. Revisa que sea el archivo correcto y que los encabezados sean iguales.")
    faltan = [c for c in esquema if c not in archivo]
    sobran = [c for c in columnas_archivo if c not in set(esquema)]
    return faltan, sobran


def revisar_complemento(columnas_archivo: Sequence[str], esquema: Iterable[str],
                        llave: Sequence[str]) -> list[str]:
    """Comprueba un archivo que agrega columnas a filas que ya existen. Devuelve las columnas nuevas."""
    if not llave:
        raise EdicionError("Para agregar columnas desde otro archivo el dataset necesita una llave que "
                           "identifique cada fila. Este dataset se cargó sin llave.")
    esquema = set(esquema)
    if sin_llave := [k for k in llave if k not in set(columnas_archivo)]:
        raise EdicionError("El archivo debe traer la llave del dataset para saber a qué fila corresponde cada "
                           "dato; no encontré: " + ", ".join(sin_llave) + ".")
    repetidas = [c for c in columnas_archivo if c in esquema and c not in set(llave)]
    if repetidas:
        raise EdicionError("Estas columnas ya existen en el dataset: " + ", ".join(repetidas) + ". Quítalas del "
                           "archivo o cámbiales el nombre, para no pisar los datos actuales.")
    nuevas = [c for c in columnas_archivo if c not in esquema]
    if not nuevas:
        raise EdicionError("El archivo no trae columnas nuevas: solo tiene la llave y columnas que ya existen.")
    return nuevas


def normalizar_llaves(registros: list[dict[str, Any]], llave: Sequence[str]) -> list[dict[str, Any]]:
    """Deja las llaves escritas igual que en la carga original: 1000.0 -> 1000 (Excel guarda como
    decimal lo que el CSV traía entero) y sin espacios sobrantes. Si no, la misma persona o código
    quedaría repetido, o el complemento no encontraría su fila."""
    for r in registros:
        for k in llave:
            v = r.get(k)
            if isinstance(v, float) and v.is_integer():
                r[k] = int(v)
            elif isinstance(v, str):
                r[k] = v.strip()
    return registros


def contar_coincidencias(engine: Engine, spec: SourceSpec, registros: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    """Llaves distintas del archivo y cuántas de ellas ya existen en el dataset."""
    llave = list(spec.primary_key)
    claves = sorted({chr(31).join(str(r[k]) for k in llave) for r in registros
                     if all(r.get(k) is not None for k in llave)})
    if not claves:
        return 0, 0
    expr = "concat_ws(chr(31), " + ", ".join(f"b._record ->> :k{i}" for i in range(len(llave))) + ")"
    consulta = f"""
        SELECT count(*) FROM unnest(CAST(:claves AS text[])) AS k(valor) WHERE k.valor IN (
            SELECT {expr} FROM origen.{quote_ident(spec.origen_table)} b JOIN meta.runs r ON r.run_id = b._run_id
            WHERE r.status IN ('success', 'success_with_warnings') AND r.kind <> 'complemento')"""
    with engine.connect() as conn:
        coinciden = conn.execute(text(consulta), {"claves": claves} | {f"k{i}": k for i, k in enumerate(llave)}
                                 ).scalar_one()
    return len(claves), coinciden


# ============================================================== filas escritas a mano
SI = {"si", "sí", "true", "verdadero", "1", "yes", "y", "s"}
NO = {"no", "false", "falso", "0", "n"}
NUM_COLOMBIA = re.compile(r"^-?\d{1,3}(\.\d{3})+(,\d+)?$")
NUM_COMA = re.compile(r"^-?\d+,\d+$")
NUM_PUNTO = re.compile(r"^-?\d+(\.\d+)?$")
FECHA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?)?$")
FECHA_LATINA = re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$")


def _numero(v: str) -> int | float:
    if NUM_COLOMBIA.match(v):
        v = v.replace(".", "").replace(",", ".")
    elif NUM_COMA.match(v):
        v = v.replace(",", ".")
    elif not NUM_PUNTO.match(v):
        raise ValueError
    return int(v) if re.fullmatch(r"-?\d+", v) else float(v)


def _fecha(v: str) -> str:
    if FECHA_ISO.match(v):
        pd.Timestamp(v)                                   # falla si el mes o el día no existen
        return v
    if m := FECHA_LATINA.match(v):
        dia, mes, anio = (int(x) for x in m.groups())
        return pd.Timestamp(year=anio, month=mes, day=dia).strftime("%Y-%m-%d")
    raise ValueError


def convertir_fila(valores: Mapping[str, str], tipos: Mapping[str, str], columnas: Sequence[str],
                   obligatorias: Iterable[str] = ()) -> dict[str, Any]:
    """Convierte lo escrito en un formulario a un registro con el tipo de cada columna.

    Lo vacío es null. Junta todos los problemas en un solo mensaje para que se corrijan de una vez.
    """
    obligatorias = set(obligatorias)
    registro: dict[str, Any] = {}
    problemas: list[str] = []
    for c in columnas:
        v = (valores.get(c) or "").strip()
        if not v:
            registro[c] = None
            if c in obligatorias:
                problemas.append(f"«{c}» es obligatoria")
            continue
        tipo = tipos.get(c, "text")
        try:
            if tipo == "numeric":
                registro[c] = _numero(v)
            elif tipo == "datetime":
                registro[c] = _fecha(v)
            elif tipo == "boolean":
                if v.lower() in SI:
                    registro[c] = True
                elif v.lower() in NO:
                    registro[c] = False
                else:
                    raise ValueError
            else:
                registro[c] = v
        except (ValueError, OverflowError):
            ayuda = {"numeric": "un número (por ejemplo 1250,5)", "datetime": "una fecha AAAA-MM-DD",
                     "boolean": "Sí o No"}[tipo]
            problemas.append(f"«{c}» debe ser {ayuda}")
    if problemas:
        raise EdicionError("Revisa estos campos: " + "; ".join(problemas) + ".")
    if all(v is None for v in registro.values()):
        raise EdicionError("Escribe al menos un valor.")
    return registro
