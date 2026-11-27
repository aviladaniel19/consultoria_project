"""Gobernanza de datos: modelo, contrato ODCS, revisión de pendientes, linaje y edición (sin base de datos)."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from plataforma import gobernanza
from plataforma.edicion import EdicionError, aplicar_gobernanza
from plataforma.registry.loader import load_file
from plataforma.registry.models import Governance, SourceSpec

ESQUEMA_ODCS = Path(__file__).parent / "datos" / "odcs-json-schema-v3.2.0.json"
ARCHIVO = """# Fuente de prueba
name: gente
title: Gente
description: Personas
owner: Facultad
type: file
connection:
  path: data/landing/gente.csv
  format: csv
primary_key: [Cédula]
"""
AHORA = datetime(2026, 11, 17, tzinfo=UTC)


def spec(**cambios) -> SourceSpec:
    base = {"name": "gente", "title": "Gente", "description": "Personas", "type": "file", "owner": "Facultad",
            "connection": {"path": "x.csv", "format": "csv"}, "primary_key": ["Cédula"]}
    return SourceSpec.model_validate(base | cambios)


# ---------------------------------------------------------------------------- modelo
def test_los_datos_personales_publicados_tal_cual_exigen_finalidad_y_base_legal():
    with pytest.raises(ValueError, match="seudonimízala o enmascárala"):
        Governance.model_validate({"columns": {"cedula": {"classification": "personal"}}})
    g = Governance.model_validate({"purpose": "Docencia", "legal_basis": "Autorización del titular",
                                   "columns": {"cedula": {"classification": "personal"}}})
    assert g.tratamiento("cedula") == "publicar"
    g = Governance.model_validate({"columns": {"cedula": {"classification": "personal", "treatment": "seudonimizar"}}})
    assert g.tratamiento("cedula") == "seudonimizar" and g.tratamiento("otra") == "publicar"


def test_una_fuente_sin_bloque_de_gobernanza_sigue_siendo_valida():
    s = spec()
    assert s.governance.classification == "publica" and s.governance.columns == {}


# -------------------------------------------------------------------------- contrato
def test_el_contrato_cumple_el_esquema_oficial_odcs():
    jsonschema = pytest.importorskip("jsonschema")
    s = spec(
        metadata={"license": "CC BY-SA 4.0", "update_frequency": "Mensual", "contact_email": "datos@usta.edu.co",
                  "category": "Educación", "publisher": "USTA"},
        governance={"steward": "Equipo de datos", "purpose": "Docencia", "legal_basis": "Ley 1712",
                    "classification": "clasificada", "retention_months": 24,
                    "columns": {"Cédula": {"classification": "personal", "treatment": "seudonimizar"}}},
        contract={"required_columns": ["Cédula"], "checks": [
            {"column": "Cédula", "rule": "not_null", "severity": "error"},
            {"column": "Cédula", "rule": "unique"},
            {"column": "edad", "rule": "range", "min": 0, "max": 120, "max_failure_rate": 0.01},
            {"column": "edad", "rule": "non_negative"},
            {"column": "ciudad", "rule": "in_set", "values": ["Bogotá", "Tunja"]},
            {"column": "ciudad", "rule": "regex", "pattern": "^[A-Z]"}]})
    columnas = [{"name": "cedula", "type": "text"}, {"name": "edad", "type": "integer", "description": "Años"},
                {"name": "ciudad", "type": "text"}, {"name": "cargado_en", "type": "timestamp with time zone"}]
    contrato = gobernanza.contrato_odcs(s, columnas, {"Cédula": "cedula", "edad": "edad", "ciudad": "ciudad"}, AHORA)

    validador = jsonschema.validators.validator_for(json.loads(ESQUEMA_ODCS.read_text(encoding="utf-8")))
    errores = list(validador(json.loads(ESQUEMA_ODCS.read_text(encoding="utf-8"))).iter_errors(contrato))
    assert errores == [], [e.message for e in errores]

    props = {p["name"]: p for p in contrato["schema"][0]["properties"]}
    assert props["cedula"]["primaryKey"] and props["cedula"]["required"]
    assert props["cedula"]["classification"] == "personal" and props["cedula"]["transformLogic"] == "seudonimizar"
    assert props["cedula"]["transformSourceObjects"] == ["origen.gente.Cédula"]
    assert [q["metric"] for q in props["cedula"]["quality"]] == ["nullValues", "duplicateValues"]
    assert props["edad"]["logicalType"] == "integer" and props["cargado_en"]["logicalType"] == "timestamp"
    assert props["ciudad"]["quality"][0]["arguments"] == {"validValues": ["Bogotá", "Tunja"]}
    assert contrato["slaProperties"][0]["value"] == 35
    assert {m["role"] for m in contrato["team"]["members"]} == {"Responsable del dato", "Custodio técnico"}
    assert {"property": "clasificacionLey1712", "value": "Pública clasificada"} in contrato["customProperties"]
    # se puede escribir como YAML (el formato que entrega la API)
    assert yaml.safe_load(yaml.safe_dump(contrato, allow_unicode=True)) == contrato


# ------------------------------------------------------------------------- revisión
def test_revisar_marca_datos_personales_sin_tratar_y_lo_que_falta():
    s = spec(owner=None)
    r = gobernanza.revisar(s, {"Cédula": "cedula"}, {"cedula", "nombre"}, None, AHORA)
    assert r.personales_expuestas == ["cedula", "nombre"]
    assert not r.ok and "Sin responsable del dato" in r.pendientes and "Sin licencia de uso" in r.pendientes
    assert r.al_dia is None                       # sin frecuencia declarada no se mide


def test_tratar_o_justificar_resuelve_los_datos_personales():
    s = spec(governance={"columns": {"Cédula": {"classification": "personal", "treatment": "seudonimizar"}}})
    r = gobernanza.revisar(s, {"Cédula": "cedula"}, {"cedula"}, None, AHORA)
    assert r.personales_expuestas == [] and r.tratadas == ["cedula"]
    s = spec(governance={"purpose": "Contacto con egresados", "legal_basis": "Autorización del titular",
                         "columns": {"nombre": {"classification": "personal"}}})
    assert gobernanza.revisar(s, {}, {"nombre"}, None, AHORA).personales_expuestas == []


def test_una_fuente_es_desactualizada_si_su_ultima_carga_supera_la_frecuencia():
    s = spec(metadata={"update_frequency": "Semanal", "license": "CC BY 4.0"}, governance={"purpose": "Docencia"})
    assert gobernanza.revisar(s, {}, set(), AHORA - timedelta(days=3), AHORA).ok
    r = gobernanza.revisar(s, {}, set(), AHORA - timedelta(days=20), AHORA)
    assert r.al_dia is False and r.pendientes == ["Desactualizada: la última carga fue hace 20 días (frecuencia semanal)"]


@pytest.mark.parametrize("texto, dias", [("Mensual", 35), ("Diaria", 2), ("SEMESTRAL", 190), ("cada rato", None),
                                         (None, None)])
def test_frecuencias(texto, dias):
    assert gobernanza.dias_frecuencia(texto) == dias


# ---------------------------------------------------------------------------- linaje
MANIFIESTO = {
    "sources": {"source.p.origen.gente": {"schema": "estandarizado", "name": "gente", "identifier": "gente"}},
    "nodes": {
        "model.p.resumen": {"resource_type": "model", "schema": "analitico", "name": "resumen",
                            "depends_on": {"nodes": ["source.p.origen.gente"]}},
        "model.p.tablero": {"resource_type": "model", "schema": "analitico", "name": "tablero", "alias": "tablero_v2",
                            "depends_on": {"nodes": ["model.p.resumen"]}},
        "test.p.unico": {"resource_type": "test", "depends_on": {"nodes": ["model.p.resumen"]}},
    },
}


def test_linaje_sigue_la_capa_de_origen_y_los_modelos_de_dbt():
    aristas = gobernanza.aristas_dbt(MANIFIESTO)
    assert aristas == {("estandarizado.gente", "analitico.resumen"), ("analitico.resumen", "analitico.tablero_v2")}
    l = gobernanza.linaje("estandarizado.gente", "gente", aristas)
    assert l == {"antes": ["origen.gente"], "despues": ["analitico.resumen", "analitico.tablero_v2"]}
    assert gobernanza.linaje("analitico.tablero_v2", None, aristas)["antes"] == ["estandarizado.gente", "analitico.resumen"]
    assert gobernanza.aristas_dbt(None) == set()


def test_un_manifiesto_ausente_o_danado_no_rompe_el_linaje(tmp_path):
    assert gobernanza.leer_manifiesto(tmp_path / "no_existe.json") is None
    (tmp_path / "m.json").write_text("{roto", encoding="utf-8")
    assert gobernanza.leer_manifiesto(tmp_path / "m.json") is None


# --------------------------------------------------------------------------- edición
@pytest.fixture
def ruta(tmp_path):
    r = tmp_path / "gente.yml"
    r.write_text(ARCHIVO, encoding="utf-8")
    return r


def test_aplicar_gobernanza_escribe_el_yaml(ruta):
    nueva, cambios = aplicar_gobernanza(
        ruta, load_file(ruta),
        {"owner": "Decanatura", "steward": "Equipo de datos", "purpose": "", "legal_basis": "",
         "classification": "clasificada", "retention_months": "24"},
        {"Cédula": ("personal", "seudonimizar"), "edad": ("publico", "publicar")}, validas=["Cédula", "edad"])
    assert nueva.owner == "Decanatura" and nueva.governance.retention_months == 24
    assert nueva.governance.columns["Cédula"].treatment == "seudonimizar" and "edad" not in nueva.governance.columns
    datos = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    assert datos["governance"] == {"steward": "Equipo de datos", "classification": "clasificada",
                                   "retention_months": 24,
                                   "columns": {"Cédula": {"classification": "personal", "treatment": "seudonimizar"}}}
    assert ruta.read_text(encoding="utf-8").startswith("# Fuente de prueba")      # el encabezado se conserva
    assert any("responsable" in c for c in cambios) and any("Cédula" in c for c in cambios)

    # volver a lo público sin roles deja el YAML limpio
    nueva, _ = aplicar_gobernanza(ruta, nueva, {"owner": "Decanatura"}, {"Cédula": ("publico", "publicar")},
                                  validas=["Cédula"])
    assert "governance" not in yaml.safe_load(ruta.read_text(encoding="utf-8"))


@pytest.mark.parametrize("campos, politicas, mensaje", [
    ({}, {"no_existe": ("personal", "enmascarar")}, "no existe en la fuente"),
    ({"retention_months": "dos"}, {}, "número entero de meses"),
    ({}, {"Cédula": ("personal", "publicar")}, "seudonimízala o enmascárala"),
])
def test_aplicar_gobernanza_rechaza_lo_invalido_sin_tocar_el_archivo(ruta, campos, politicas, mensaje):
    with pytest.raises(EdicionError, match=mensaje):
        aplicar_gobernanza(ruta, load_file(ruta), campos, politicas, validas=["Cédula"])
    assert ruta.read_text(encoding="utf-8") == ARCHIVO
