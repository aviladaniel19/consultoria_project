"""Edición de un dataset: reglas y validaciones (sin base de datos)."""
import pytest
import yaml

from plataforma.edicion import (
    EdicionError,
    aplicar_columnas,
    convertir_fila,
    normalizar_llaves,
    revisar_complemento,
    revisar_registros,
    subir_tope,
)
from plataforma.registry.loader import load_file

ARCHIVO = """# Fuente creada desde la plataforma web el 2026-11-07 10:21.
# Se puede editar a mano.

name: gente
title: Gente
description: Personas
type: file
connection:
  path: data/landing/gente.csv
  format: csv
primary_key:
- cedula
contract:
  required_columns: [cedula, nombre]
"""
API = """name: municipios
description: Municipios
type: rest
connection:
  base_url: https://www.datos.gov.co/resource/gdxc-w37w.json
  auth:
    type: header
    header: X-App-Token
    value: "${SOCRATA_APP_TOKEN:-sin-token}"
max_records: 1000
"""
TODAS = ["cedula", "nombre", "ciudad", "edad"]


@pytest.fixture
def gente(tmp_path):
    ruta = tmp_path / "gente.yml"
    ruta.write_text(ARCHIVO, encoding="utf-8")
    return ruta, load_file(ruta)


def aplicar(gente, incluir=TODAS, nombres=None, desc=None):
    ruta, spec = gente
    return aplicar_columnas(ruta, spec, TODAS, incluir, nombres or {}, desc or {})


def test_quitar_columnas_guarda_en_el_yaml_y_conserva_el_encabezado(gente):
    ruta, _ = gente
    spec, cambios = aplicar(gente, incluir=["cedula", "nombre"])
    assert spec.exclude_columns == ["ciudad", "edad"] and cambios.quitadas == ["ciudad", "edad"]
    texto = ruta.read_text(encoding="utf-8")
    assert texto.startswith("# Fuente creada desde la plataforma web") and "exclude_columns" in texto
    assert "Columnas quitadas del dataset: ciudad, edad." == cambios.texto()
    assert not list(ruta.parent.glob("*.tmp"))                         # sin archivos temporales


def test_volver_a_incluir_una_columna_limpia_el_yaml(gente):
    ruta, _ = gente
    spec, _ = aplicar(gente, incluir=["cedula", "nombre", "edad"])
    assert spec.exclude_columns == ["ciudad"]
    spec, cambios = aplicar_columnas(ruta, spec, TODAS, TODAS, {}, {})
    assert cambios.incluidas == ["ciudad"] and spec.exclude_columns == []
    assert "exclude_columns" not in ruta.read_text(encoding="utf-8")


def test_una_columna_que_no_existe_se_rechaza_y_no_se_ignora(gente):
    ruta, spec = gente
    antes = ruta.read_text(encoding="utf-8")
    # p. ej. un formulario viejo o con los acentos dañados: no debe quedar sin efecto en silencio
    with pytest.raises(EdicionError, match="«Ciudád» no existe en la fuente"):
        aplicar_columnas(ruta, spec, ["cedula", "nombre", "Ciudád"], ["cedula", "nombre"], {}, {}, validas=TODAS)
    assert ruta.read_text(encoding="utf-8") == antes
    spec, _ = aplicar_columnas(ruta, spec, TODAS, ["cedula", "nombre"], {}, {}, validas=TODAS)
    assert spec.exclude_columns == ["ciudad", "edad"]


def test_la_llave_no_se_puede_quitar_ni_dejar_el_dataset_vacio(gente):
    ruta, _ = gente
    antes = ruta.read_text(encoding="utf-8")
    with pytest.raises(EdicionError, match="La llave no se puede quitar: cedula"):
        aplicar(gente, incluir=["nombre", "edad"])
    assert ruta.read_text(encoding="utf-8") == antes                   # un error no toca el archivo
    sin_llave = ruta.with_name("sinllave.yml")
    sin_llave.write_text(ARCHIVO.replace("primary_key:\n- cedula\n", "").replace("name: gente", "name: sinllave"),
                         encoding="utf-8")
    with pytest.raises(EdicionError, match="al menos una columna"):
        aplicar_columnas(sin_llave, load_file(sin_llave), TODAS, [], {}, {})


def test_renombrar_y_describir_columnas(gente):
    ruta, _ = gente
    spec, cambios = aplicar(gente, nombres={"nombre": "Nombre completo", "edad": "edad"},
                            desc={"nombre": "  Nombre de la persona  "})
    assert spec.column_names == {"nombre": "Nombre completo"}          # "edad" ya era su nombre por defecto
    assert spec.metadata.column_descriptions == {"nombre": "Nombre de la persona"}
    assert cambios.renombradas == [("nombre", "Nombre completo")] and cambios.descritas == ["nombre"]
    # volver al nombre por defecto elimina el cambio de nombre
    spec, cambios = aplicar_columnas(ruta, spec, TODAS, TODAS, {"nombre": "nombre"}, {"nombre": "Nombre de la persona"})
    assert spec.column_names == {} and cambios.renombradas == [("nombre", "nombre")]


@pytest.mark.parametrize("nombres,mensaje", [
    ({"edad": "Nombre"}, "Dos columnas quedarían con el nombre «nombre»"),
    ({"edad": "cargado_en"}, "reservado"),
])
def test_nombres_repetidos_o_reservados(gente, nombres, mensaje):
    with pytest.raises(EdicionError, match=mensaje):
        aplicar(gente, nombres=nombres)


def test_descripcion_demasiado_larga(gente):
    with pytest.raises(EdicionError, match="supera los 300"):
        aplicar(gente, desc={"edad": "x" * 301})


def test_los_secretos_de_una_api_no_se_interpolan_al_editar(tmp_path):
    ruta = tmp_path / "municipios.yml"
    ruta.write_text(API, encoding="utf-8")
    spec = subir_tope(ruta, load_file(ruta), 5000)
    assert spec.max_records == 5000
    assert "${SOCRATA_APP_TOKEN:-sin-token}" in ruta.read_text(encoding="utf-8")
    assert yaml.safe_load(ruta.read_text(encoding="utf-8"))["connection"]["auth"]["value"] == "${SOCRATA_APP_TOKEN:-sin-token}"


def test_subir_el_tope_de_una_api_se_valida(tmp_path, gente):
    ruta = tmp_path / "municipios.yml"
    ruta.write_text(API, encoding="utf-8")
    spec = load_file(ruta)
    with pytest.raises(EdicionError, match="mayor que el actual"):
        subir_tope(ruta, spec, 1000)
    with pytest.raises(EdicionError, match="5.000.000"):
        subir_tope(ruta, spec, 6_000_000)
    with pytest.raises(EdicionError, match="Solo las fuentes de API"):
        subir_tope(*gente, 10)


def test_registros_de_otro_archivo_deben_tener_la_misma_estructura():
    esquema = ["cedula", "nombre", "ciudad", "edad"]
    assert revisar_registros(["nombre", "cedula", "ciudad", "edad"], esquema, ["cedula"]) == ([], [])
    assert revisar_registros(["cedula", "nombre", "pais"], esquema, ["cedula"]) == (["ciudad", "edad"], ["pais"])
    with pytest.raises(EdicionError, match="no trae la llave del dataset: cedula"):
        revisar_registros(["nombre", "ciudad", "edad"], esquema, ["cedula"])
    with pytest.raises(EdicionError, match="coinciden 1 de las 4 columnas"):
        revisar_registros(["cedula", "a", "b"], esquema, ["cedula"])
    assert revisar_registros(["x", "ciudad", "nombre"], esquema, [])[0] == ["cedula", "edad"]   # sin llave basta la mitad


def test_columnas_desde_otro_archivo_necesitan_llave_y_columnas_nuevas():
    esquema = ["cedula", "nombre", "ciudad"]
    assert revisar_complemento(["cedula", "salario", "cargo"], esquema, ["cedula"]) == ["salario", "cargo"]
    with pytest.raises(EdicionError, match="necesita una llave"):
        revisar_complemento(["cedula", "salario"], esquema, [])
    with pytest.raises(EdicionError, match="no encontré: cedula"):
        revisar_complemento(["salario"], esquema, ["cedula"])
    with pytest.raises(EdicionError, match="Estas columnas ya existen en el dataset: ciudad"):
        revisar_complemento(["cedula", "ciudad", "salario"], esquema, ["cedula"])
    with pytest.raises(EdicionError, match="no trae columnas nuevas"):
        revisar_complemento(["cedula"], esquema, ["cedula"])


def test_las_llaves_se_normalizan_como_en_la_carga_original():
    filas = [{"id": 1000.0, "n": 1.5}, {"id": " A-7 ", "n": None}, {"id": 12.5, "n": 3}]
    assert normalizar_llaves(filas, ["id"]) == [{"id": 1000, "n": 1.5}, {"id": "A-7", "n": None},
                                                {"id": 12.5, "n": 3}]


TIPOS = {"cedula": "numeric", "nombre": "text", "ingreso": "datetime", "activo": "boolean", "salario": "numeric"}


def test_convertir_fila_escrita_a_mano():
    fila = convertir_fila({"cedula": "1.020.345", "nombre": " Ana ", "ingreso": "31/12/2025", "activo": "Sí",
                           "salario": "1.250.000,5"}, TIPOS, list(TIPOS), ["cedula"])
    assert fila == {"cedula": 1020345, "nombre": "Ana", "ingreso": "2025-12-31", "activo": True, "salario": 1250000.5}
    fila = convertir_fila({"cedula": "7", "salario": "12,5", "ingreso": "2026-03-04 10:30", "activo": "no"},
                          TIPOS, list(TIPOS))
    assert fila["salario"] == 12.5 and fila["ingreso"] == "2026-03-04 10:30" and fila["activo"] is False
    assert fila["nombre"] is None                                      # lo vacío queda sin dato


def test_convertir_fila_junta_todos_los_problemas():
    with pytest.raises(EdicionError) as e:
        convertir_fila({"cedula": "abc", "ingreso": "ayer", "activo": "tal vez", "salario": "1.2.3"}, TIPOS, list(TIPOS),
                       ["cedula", "nombre"])
    m = str(e.value)
    assert "«cedula» debe ser un número" in m and "«ingreso» debe ser una fecha" in m
    assert "«activo» debe ser Sí o No" in m and "«salario» debe ser un número" in m
    with pytest.raises(EdicionError, match="«nombre» es obligatoria"):
        convertir_fila({"cedula": "1"}, TIPOS, list(TIPOS), ["nombre"])
    with pytest.raises(EdicionError, match="Escribe al menos un valor"):
        convertir_fila({}, TIPOS, list(TIPOS))
    with pytest.raises(EdicionError, match="«ingreso» debe ser una fecha"):
        convertir_fila({"ingreso": "31/02/2025"}, TIPOS, list(TIPOS))   # el 31 de febrero no existe
