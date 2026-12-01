"""Prueba de punta a punta contra PostgreSQL real con una API simulada.

    PLATAFORMA_TEST_DATABASE_URL=postgresql+psycopg://... pytest tests/test_integracion.py
"""
import json
import os
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from cuentas import CLAVE, crear_cuenta
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url, text
from typer.testing import CliRunner

from plataforma import publicacion
from plataforma.api.main import app, db
from plataforma.cli import app as cli_app
from plataforma.config import get_settings
from plataforma.ingestion.engine import run_source
from plataforma.registry.models import SourceSpec
from plataforma.seguridad import intentos_clave
from plataforma.storage.db import bootstrap, get_engine

URL_DB = os.environ.get("PLATAFORMA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL_DB, reason="define PLATAFORMA_TEST_DATABASE_URL")
API = "https://api.ejemplo.com/procesos"
# las dos casillas independientes que exigen el ingreso y los formularios con datos personales
CASILLAS = {"acepto_terminos": "1", "acepto_datos": "1"}

SPEC = SourceSpec.model_validate({
    "name": "procesos_demo",
    "description": "fuente simulada",
    "tags": ["demo"],
    "type": "rest",
    "connection": {"base_url": API, "auth": {"type": "bearer", "token": "secreto-123"}},
    "pagination": {"type": "offset", "limit_param": "$limit", "offset_param": "$offset", "page_size": 2},
    "incremental": {"cursor_field": "fecha", "initial_value": "2026-01-01",
                    "filter": {"param": "$where", "template": "{field} > '{value}'"}},
    "primary_key": ["id"],
    "contract": {"required_columns": ["id", "fecha"],
                 "checks": [{"column": "id", "rule": "not_null", "severity": "error"},
                            {"column": "precio", "rule": "non_negative"}]},
})


def servir(datos):
    def handler(request: httpx.Request) -> httpx.Response:
        corte = request.url.params["$where"].split("'")[1]
        nuevos = [d for d in datos if d["fecha"] > corte]
        off, lim = int(request.url.params["$offset"]), int(request.url.params["$limit"])
        return httpx.Response(200, json=nuevos[off : off + lim])
    return handler


@pytest.fixture(autouse=True)
def api_abierta(monkeypatch):
    # que las claves de un .env local no cambien el resultado de las pruebas
    monkeypatch.setattr(get_settings(), "api_keys", "")
    intentos_clave.reiniciar()               # el limitador de intentos vive en memoria del proceso


@pytest.fixture(scope="module")
def engine():
    eng = create_engine(URL_DB)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS origen, estandarizado, analitico, meta, acceso CASCADE"))
    bootstrap(eng)
    yield eng
    eng.dispose()


@respx.mock
def test_ciclo_completo(engine):
    lote1 = [
        {"id": "1", "fecha": "2026-02-01T00:00:00.000", "precio": "100"},
        {"id": "2", "fecha": "2026-02-02T00:00:00.000", "precio": "-3"},
        {"id": "3", "fecha": "2026-02-03T00:00:00.000", "precio": "50"},
    ]
    respx.get(API).mock(side_effect=servir(lote1))
    r1 = run_source(engine, SPEC, client=httpx.Client())
    assert r1.status == "success_with_warnings"          # precio negativo es solo advertencia
    assert (r1.loaded, r1.schema_version) == (3, 1)
    assert r1.cursor_after == "2026-02-03T00:00:00.000"

    # segunda carga: solo lo nuevo, aparece una columna y un id nulo (regla de severidad error)
    lote2 = lote1 + [
        {"id": "4", "fecha": "2026-02-04T00:00:00.000", "precio": "10", "entidad": "MinTIC"},
        {"id": None, "fecha": "2026-02-05T00:00:00.000", "precio": "20", "entidad": "DANE"},
    ]
    respx.get(API).mock(side_effect=servir(lote2))
    r2 = run_source(engine, SPEC, client=httpx.Client())
    assert r2.status == "failed_quality" and r2.loaded == 2
    assert r2.schema_version == 2 and r2.schema_changes["added"] == ["entidad"]
    assert r2.cursor_after == "2026-02-05T00:00:00.000"

    # tercera carga: nada nuevo
    r3 = run_source(engine, SPEC, client=httpx.Client())
    assert (r3.status, r3.loaded) == ("success", 0)

    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM origen.procesos_demo")).scalar() == 5
        spec_guardado = c.execute(text("SELECT spec FROM meta.sources WHERE name='procesos_demo'")).scalar()
        assert spec_guardado["connection"]["auth"]["token"] == "***"      # sin secretos en el catálogo
        perfiles = c.execute(text("SELECT count(*) FROM meta.column_profiles")).scalar()
        assert perfiles == 3 + 4

    # una API que falla queda registrada sin dejar filas
    respx.get(API).mock(return_value=httpx.Response(404, text="no existe"))
    r4 = run_source(engine, SPEC, client=httpx.Client())
    assert r4.status == "failed" and "404" in r4.error

    # la API de servicio descubre la fuente sola
    def override():
        with engine.connect() as conn:
            yield conn
    app.dependency_overrides[db] = override
    with engine.begin() as c:
        c.execute(text("CREATE TABLE analitico.demo AS SELECT 1 AS x UNION SELECT 2"))
    cli = TestClient(app)
    fuentes = cli.get("/sources").json()
    assert fuentes[0]["name"] == "procesos_demo" and fuentes[0]["last_status"] == "failed"
    assert cli.get("/sources", params={"tag": "otro"}).json() == []
    detalle = cli.get("/sources/procesos_demo").json()
    assert "entidad" in detalle["schema"]["columns"]
    assert len(cli.get("/sources/procesos_demo/runs").json()) == 4
    assert len(cli.get("/sources/procesos_demo/profile-history/precio").json()) == 2
    assert cli.get(f"/runs/{r2.run_id}/quality").json()[0]["passed"] is False
    assert cli.get("/datasets").json()[0]["name"] == "demo"
    ds = cli.get("/datasets/analitico/demo", params={"order_by": "-x"}).json()
    assert ds["total"] == 2 and ds["data"][0]["x"] == 2
    assert cli.get("/datasets/analitico/demo", params={"order_by": "x; drop table x"}).status_code == 400
    assert cli.get("/datasets/analitico/no_existe").status_code == 404
    app.dependency_overrides.clear()


def test_clave_api_lector_y_mcp(engine, monkeypatch):
    """Usa los datos que dejó test_ciclo_completo (procesos_demo y analitico.demo)."""
    settings = get_settings()

    # API con cuentas: /health sigue público, el resto exige la clave personal de una cuenta en X-API-Key
    def override():
        with engine.connect() as conn:
            yield conn
    app.dependency_overrides[db] = override
    monkeypatch.setattr(settings, "database_url", URL_DB)
    monkeypatch.setattr(settings, "acceso", "usuarios")
    get_engine.cache_clear()
    docente = crear_cuenta(engine, "docente.integracion@prueba.example", "usuario", ("docente",), "docente")
    cli = TestClient(app)
    assert cli.get("/health").status_code == 200
    assert cli.get("/sources").status_code == 401
    assert cli.get("/sources", headers={"X-API-Key": "pd_00000000_" + "x" * 30}).status_code == 401
    assert cli.get("/sources", headers=docente.cabeceras).status_code == 200
    app.dependency_overrides.clear()
    monkeypatch.setattr(settings, "acceso", "abierto_local")

    # usuario de solo lectura: ve analitico y meta, no puede escribir ni ver la capa de origen
    r = CliRunner().invoke(cli_app, ["crear-lector", "lector_prueba", "--clave", "clave:con%raros'"])
    assert r.exit_code == 0, r.output
    url_lector = make_url(URL_DB).set(username="lector_prueba", password="clave:con%raros'")
    lector = create_engine(url_lector)
    with lector.connect() as c:
        assert c.execute(text("SELECT sum(x) FROM analitico.demo")).scalar() == 3
        assert c.execute(text("SELECT count(*) FROM meta.v_catalogo")).scalar() >= 1
    for tabla in ("meta.runs", "meta.column_profiles"):      # del catálogo solo se lee la vista
        with lector.connect() as c, pytest.raises(Exception, match="permission denied"):
            c.execute(text(f"SELECT count(*) FROM {tabla}"))
    with lector.connect() as c, pytest.raises(Exception, match="permission denied"):
        c.execute(text("SELECT 1 FROM origen.procesos_demo"))
    with lector.connect() as c, pytest.raises(Exception, match="permission denied"):
        c.execute(text("INSERT INTO analitico.demo VALUES (9)"))
    lector.dispose()

    # herramientas MCP conectadas como el lector
    pytest.importorskip("mcp")
    from plataforma import mcp_server

    monkeypatch.setattr(settings, "mcp_database_url", url_lector.render_as_string(hide_password=False))
    assert json.loads(mcp_server.listar_fuentes())[0]["name"] == "procesos_demo"
    assert json.loads(mcp_server.listar_datasets("analitico"))[0]["name"] == "demo"
    assert json.loads(mcp_server.describir_dataset("analitico", "demo"))["columnas"][0]["name"] == "x"
    assert json.loads(mcp_server.consultar_dataset("analitico", "demo", ordenar_por="-x"))["data"][0]["x"] == 2
    res = json.loads(mcp_server.consulta_sql("SELECT sum(x)::int AS s FROM demo WHERE 'a%' LIKE 'a%'"))
    assert res == {"columnas": ["s"], "filas": [{"s": 3}], "truncado": False}
    assert "error" in json.loads(mcp_server.consulta_sql("SELECT * FROM no_existe"))
    assert "error" in json.loads(mcp_server.consulta_sql("WITH b AS (DELETE FROM demo RETURNING *) SELECT * FROM b"))
    assert "error" in json.loads(mcp_server.listar_datasets("origen"))
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM analitico.demo")).scalar() == 2   # nada se borró
    get_engine.cache_clear()


def test_frontend_y_filtros(engine, monkeypatch):
    """Recorre el frontend y los filtros de la API con los datos de las pruebas anteriores."""
    from plataforma.web import rutas

    def override():
        with engine.connect() as conn:
            yield conn
    app.dependency_overrides[db] = override
    app.dependency_overrides[rutas.conexion] = override
    with engine.begin() as c:
        c.execute(text("INSERT INTO analitico.demo VALUES (NULL), (30)"))
        c.execute(text("COMMENT ON TABLE analitico.demo IS 'Tabla de demostración\nValores de prueba.'"))
    cli = TestClient(app)
    hx = {"HX-Request": "true"}

    # catálogo, buscador y filtro por texto sin tildes
    pagina = cli.get("/").text
    assert "Tabla de demostración" in pagina and '<b class="num">4 filas</b>' in pagina
    # el marco de la página: panel lateral con los datasets recientes y el estado del servicio
    assert 'class="reciente" href="/datos/analitico/demo"' in pagina and "GET /health" in pagina
    assert "Tabla de demostración" in cli.get("/", params={"q": "demostracion"}, headers=hx).text
    assert "No encontramos" in cli.get("/", params={"q": "zzz"}, headers=hx).text
    assert "/datos/analitico/demo" in cli.get("/buscar", params={"q": "demo"}).text

    # ficha y pestañas; sin fuente vinculada no hay pestaña de calidad
    ficha = cli.get("/datos/analitico/demo")
    assert ficha.status_code == 200 and "Valores de prueba." in ficha.text and 'data-pestana="calidad"' not in ficha.text
    columnas = cli.get("/datos/analitico/demo/columnas", headers=hx).text
    assert "Mediana" in columnas and "<svg" in columnas and "25,0 %" in columnas    # 1 vacío de 4
    assert "analitico.demo" in cli.get("/datos/analitico/demo/uso", headers=hx).text
    assert cli.get("/datos/analitico/demo/calidad", headers=hx).status_code == 404
    assert cli.get("/datos/analitico/no_existe").status_code == 404

    # explorador: filtro, orden, valor inválido y descarga
    r = cli.get("/explorar/analitico/demo", params={"fc": "x", "fo": "ge", "fv": "2", "orden": "-x"}, headers=hx)
    assert "2</b> filas coinciden" in r.text
    assert r.text.index('<td class="n">30</td>') < r.text.index('<td class="n">2</td>')   # orden descendente
    r = cli.get("/explorar/analitico/demo", params={"fc": "x", "fo": "gt", "fv": "abc"})
    assert r.status_code == 200 and "valor de filtro no válido" in r.text
    csv_excel = cli.get("/explorar/analitico/demo/csv", params={"fc": "x", "fo": "no_vacio", "fv": "", "sep": ";"})
    assert csv_excel.text.splitlines() == ["﻿x", "1", "2", "30"]
    assert "salud" in cli.get("/salud").text.lower() and "procesos_demo" in cli.get("/salud").text

    # filtros y CSV en la API
    d = cli.get("/datasets/analitico/demo", params={"filtro": ["x:ge:2"], "order_by": "-x"}).json()
    assert d["total"] == 2 and d["data"][0]["x"] == 30 and d["filters"] == ["x:ge:2"]
    assert cli.get("/datasets/analitico/demo", params={"filtro": "x:ge:abc"}).status_code == 400
    assert cli.get("/datasets/analitico/demo", params={"filtro": "y:eq:1"}).status_code == 400
    assert cli.get("/datasets/analitico/demo/csv").text.splitlines()[0] == "﻿x"

    # con cuentas, el frontend pide ingresar una vez y recuerda la sesión
    monkeypatch.setattr(get_settings(), "acceso", "usuarios")
    front = crear_cuenta(engine, "front@prueba.example", "usuario", ("api",))
    anonimo = TestClient(app)
    r = anonimo.get("/explorar", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/ingresar?siguiente=%2Fexplorar"
    assert anonimo.get("/buscar", params={"q": "x"}, headers=hx).headers["HX-Redirect"].startswith("/ingresar")
    datos = {"correo": "front@prueba.example", "clave": "mala", "siguiente": "/explorar"}
    assert "error=1" in anonimo.post("/ingresar", data=datos, follow_redirects=False).headers["location"]
    r = anonimo.post("/ingresar", data=datos | {"clave": CLAVE, "siguiente": "https://otro.com"}, follow_redirects=False)
    assert r.headers["location"] == "/" and "httponly" in r.headers["set-cookie"].lower()
    assert anonimo.get("/explorar").status_code == 200
    assert anonimo.get("/static/css/app.css").status_code == 200

    # tras 10 intentos fallidos desde la misma IP, ni la contraseña correcta entra por un rato
    for _ in range(10):
        anonimo.post("/ingresar", data={"correo": "otra@prueba.example", "clave": "mala"}, follow_redirects=False)
    r = anonimo.post("/ingresar", data=datos | {"clave": CLAVE}, follow_redirects=False)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert cli.get("/sources", headers=front.cabeceras).status_code == 429
    monkeypatch.setattr(get_settings(), "acceso", "abierto_local")
    app.dependency_overrides.clear()
    with engine.begin() as c:
        c.execute(text("DELETE FROM analitico.demo WHERE x IS NULL OR x = 30"))


def test_publicacion_automatica(engine):
    """test_ciclo_completo publicó estandarizado.procesos_demo sin escribir SQL."""
    from plataforma.publicacion import publicar

    with engine.connect() as c:
        # la segunda carga quedó en cuarentena: solo llegan las 3 filas de la primera
        assert c.execute(text("SELECT count(*) FROM estandarizado.procesos_demo")).scalar() == 3
        tipos = dict(c.execute(text("""SELECT column_name, data_type FROM information_schema.columns
                                       WHERE table_schema = 'estandarizado' AND table_name = 'procesos_demo'""")).all())
        assert tipos["precio"] == "numeric" and tipos["fecha"].startswith("timestamp")
        assert {"cargado_en", "id_carga"} <= tipos.keys()
        assert "entidad" not in tipos          # esa columna solo llegó en la carga en cuarentena
        assert c.execute(text("SELECT construida_por FROM meta.construcciones "
                              "WHERE tabla = 'estandarizado.procesos_demo'")).scalar() == "plataforma"
        assert c.execute(text("SELECT obj_description('estandarizado.procesos_demo'::regclass)")).scalar() \
            == "Procesos demo\nfuente simulada"
    # una tabla que construye dbt nunca se sobrescribe
    with engine.begin() as c:
        c.execute(text("UPDATE meta.construcciones SET construida_por = 'dbt' WHERE tabla = 'estandarizado.procesos_demo'"))
    assert publicar(engine, SPEC) is None
    with engine.begin() as c:
        c.execute(text("UPDATE meta.construcciones SET construida_por = 'plataforma' "
                       "WHERE tabla = 'estandarizado.procesos_demo'"))
    assert publicar(engine, SPEC).filas == 3


def test_carga_desde_la_web(engine, tmp_path, monkeypatch):
    """Subir un archivo, revisar, publicar, reemplazar y eliminar, todo desde la web."""
    from plataforma.web import rutas, tareas

    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", URL_DB)
    monkeypatch.setattr(settings, "sources_dir", tmp_path / "sources")
    monkeypatch.setattr(settings, "landing_dir", tmp_path / "landing")
    get_engine.cache_clear()

    def override():
        with engine.connect() as conn:
            yield conn
    app.dependency_overrides[rutas.conexion] = override
    cli = TestClient(app)
    ejemplo = Path(__file__).resolve().parents[1] / "ejemplos" / "iris_excel_colombia.csv"

    with ejemplo.open("rb") as fh:
        r = cli.post("/cargar/archivo", files={"archivo": (ejemplo.name, fh)},
                     data={"titulo": "Flores", "etiquetas": "biología"}, follow_redirects=False)
    assert r.headers["location"] == "/cargar/revisar/flores"
    revision = cli.get("/cargar/revisar/flores").text
    assert "largo_del_sepalo_cm" in revision and "número" in revision          # ; y coma decimal detectados
    assert "En la vista previa" in revision and "Metadatos para datos abiertos" in revision
    columnas = ["Largo del sépalo (cm)", "Ancho del sépalo (cm)", "Largo del pétalo (cm)", "Ancho del pétalo (cm)",
                "Especie"]
    r = cli.post("/cargar/publicar/flores", follow_redirects=False, data={
        "llave": "", "obligatorias": ["Especie"], "vista": ["Especie", "Largo del pétalo (cm)"],
        "col": columnas, "desc": ["", "", "Largo del pétalo, medido en centímetros", "", "Especie de la flor (Iris)"],
        "entidad": "Universidad Santo Tomás", "correo": "datos@usta.edu.co", "categoria": "Educación",
        "frecuencia": "Anual", "cobertura": "Nacional", "licencia": "CC BY-SA 4.0"} | CASILLAS)
    assert r.headers["location"] == "/cargar/progreso/flores"
    t = tareas.resumen(tareas.esperar("flores"))
    assert (t["estado"], t["cargados"], t["publicada"], t["filas_publicadas"]) == (
        "success", 150, "estandarizado.flores", 150)
    assert "Ver el dataset" in cli.get("/cargar/progreso/flores").text
    assert (tmp_path / "sources" / "flores.yml").exists()

    with engine.connect() as c:
        tipo = c.execute(text("SELECT data_type FROM information_schema.columns WHERE table_schema = 'estandarizado'"
                              " AND table_name = 'flores' AND column_name = 'largo_del_sepalo_cm'")).scalar()
        assert tipo == "numeric"
    assert "Flores" in cli.get("/").text and "#biologia" in cli.get("/").text
    spec = yaml.safe_load((tmp_path / "sources" / "flores.yml").read_text(encoding="utf-8"))
    assert spec["preview_columns"] == ["Especie", "Largo del pétalo (cm)"]
    assert spec["metadata"]["publisher"] == "Universidad Santo Tomás" and len(spec["metadata"]["column_descriptions"]) == 2

    # vista previa: solo las columnas seleccionadas en el cargue, y con filtros
    hx = {"HX-Request": "true"}
    vista = cli.get("/datos/estandarizado/flores").text
    encabezados = vista.split("<thead>")[1].split("</thead>")[0]
    assert "especie" in encabezados and "largo_del_petalo_cm" in encabezados
    assert "largo_del_sepalo_cm" not in encabezados and "cargado_en" not in encabezados
    assert "<b>2</b> de 7 columnas (las seleccionadas en el cargue)" in vista
    filtrada = cli.get("/datos/estandarizado/flores/vista", headers=hx,
                       params={"fc": "especie", "fo": "eq", "fv": "setosa"}).text
    assert "<b>50</b>" in filtrada and "que cumplen los filtros" in filtrada and "versicolor" not in filtrada
    assert "fc=especie&amp;fo=eq&amp;fv=setosa" in filtrada                     # el enlace al explorador los conserva
    assert "role=\"alert\"" in cli.get("/datos/estandarizado/flores/vista", headers=hx,
                                        params={"fc": "largo_del_petalo_cm", "fo": "gt", "fv": "abc"}).text
    assert "largo_del_sepalo_cm" in cli.get("/explorar/estandarizado/flores").text    # el explorador tiene todas
    with engine.connect() as c:      # la descripción del cargue queda como comentario de la columna
        assert "medido en centímetros" in c.execute(text(
            "SELECT col_description('estandarizado.flores'::regclass, 3)")).scalar()

    # salud de los datos, agrupada por tipo de dato
    salud = cli.get("/salud").text
    assert "Salud de los datos por tipo" in salud and "Numéricos 4 · Texto 1" in salud
    assert salud.index('aria-label="Columnas de tipo Numéricos"') < salud.index('aria-label="Columnas de tipo Texto"')

    # motor de calidad MinTIC: reporte antes y después de la limpieza, con comparativo
    with engine.connect() as c:
        etapas = dict(c.execute(text("SELECT etapa, score FROM meta.calidad_mintic WHERE source_name = 'flores'")).all())
    assert set(etapas) == {"antes", "despues"}
    rep = cli.get("/sources/flores/calidad-mintic").json()
    assert rep["despues"]["nivel_cumplimiento"] in ("Básico", "Avanzado", "Excelente")
    assert rep["comparativo"]["filas_antes"] == 150 and rep["comparativo"]["filas_despues"] == 150
    codigos = {h["codigo"] for h in rep["despues"]["hallazgos_errores"]}
    assert "ERR008_3" in codigos and "ERR002" not in codigos       # 3 columnas sin describir; metadatos completos
    assert rep["comparativo"]["score_despues"] == pytest.approx(float(etapas["despues"]))
    calidad = cli.get("/datos/estandarizado/flores/calidad", headers=hx).text
    assert "Calidad según los lineamientos de MinTIC" in calidad and "ERR008_3" in calidad
    assert "Calidad según MinTIC" in cli.get("/cargar/progreso/flores").text
    assert cli.get("/sources/no_existe/calidad-mintic").status_code == 404

    # indicadores sugeridos según el esquema
    kpis = cli.get("/datos/estandarizado/flores/indicadores", headers=hx).text
    assert "Distribución por especie" in kpis and "Total de registros" in kpis and "estandarizado.flores" in kpis

    # bitácora: nota automática del cargue, agregar, validar y editar
    bitacora = cli.get("/datos/estandarizado/flores/bitacora", headers=hx).text
    assert "Cargue de 150 registros" in bitacora and "Calidad MinTIC" in bitacora and "Agregar una nota" in bitacora
    r = cli.post("/datos/estandarizado/flores/bitacora", headers=hx,
                 data={"categoria": "limpieza", "autor": "Daniel", "texto": "Se excluyen las flores sin especie."} | CASILLAS)
    assert "Se excluyen las flores sin especie." in r.text and "Decisión de limpieza" in r.text
    assert "Elige un tipo" in cli.post("/datos/estandarizado/flores/bitacora", headers=hx,
                                       data={"categoria": "otra", "autor": "D", "texto": "x"}).text
    with engine.connect() as c:
        manual, auto = c.execute(text("SELECT min(id) FILTER (WHERE NOT automatica), min(id) FILTER (WHERE automatica)"
                                      " FROM meta.bitacora WHERE tabla = 'estandarizado.flores'")).one()
    assert 'name="texto"' in cli.get(f"/bitacora/nota/{manual}", headers=hx).text
    r = cli.post(f"/bitacora/nota/{manual}", headers=hx,
                 data={"categoria": "tratamiento", "autor": "Daniel", "texto": "Texto corregido."} | CASILLAS)
    assert "Texto corregido." in r.text and "editada el" in r.text and "Tratamiento aplicado" in r.text
    assert cli.post(f"/bitacora/nota/{auto}", data={"categoria": "datos", "autor": "x", "texto": "y"}).status_code == 404

    # una fuente con el mismo nombre se rechaza; el reemplazo exige la misma extensión
    with ejemplo.open("rb") as fh:
        assert "Ya existe" in cli.post("/cargar/archivo", files={"archivo": (ejemplo.name, fh)},
                                       data={"titulo": "Flores"}).text
    assert cli.post("/fuentes/flores/archivo", files={"archivo": ("x.xlsx", b"x")}).status_code == 400
    with ejemplo.open("rb") as fh:
        cli.post("/fuentes/flores/archivo", files={"archivo": (ejemplo.name, fh)})
    assert tareas.resumen(tareas.esperar("flores"))["filas_publicadas"] == 150      # sin llave: reemplaza
    with engine.connect() as c:       # el catálogo lee las filas guardadas al publicar, sin contarlas
        assert c.execute(text("SELECT filas FROM meta.construcciones WHERE tabla = 'estandarizado.flores'"))\
            .scalar() == 150

    # un reemplazo que supera el máximo se rechaza y deja intacto el archivo anterior
    original = (tmp_path / "landing" / "flores.csv").read_bytes()
    monkeypatch.setattr(settings, "max_subida_mb", 0)
    with ejemplo.open("rb") as fh:
        assert cli.post("/fuentes/flores/archivo", files={"archivo": (ejemplo.name, fh)}).status_code == 413
    assert (tmp_path / "landing" / "flores.csv").read_bytes() == original
    assert not list((tmp_path / "landing").glob(".subida-*"))                         # sin temporales

    # con cuentas, solo administración puede cargar
    monkeypatch.setattr(settings, "acceso", "usuarios")
    lector = TestClient(app, cookies=crear_cuenta(engine, "lectora.flores@prueba.example").cookies)
    jefe = TestClient(app, cookies=crear_cuenta(engine, "jefe.flores@prueba.example", "admin").cookies)
    assert lector.get("/cargar").status_code == 403 and 'href="/cargar"' not in lector.get("/").text
    assert jefe.get("/cargar").status_code == 200 and 'href="/cargar"' in jefe.get("/").text
    assert lector.post("/fuentes/flores/eliminar").status_code == 403
    assert lector.post("/datos/estandarizado/flores/bitacora",
                       data={"categoria": "datos", "autor": "x", "texto": "y"}).status_code == 403
    leida = lector.get("/datos/estandarizado/flores/bitacora", headers={"HX-Request": "true"}).text
    assert "Texto corregido." in leida and "Agregar una nota" not in leida and ">Editar<" not in leida

    # eliminar borra configuración, archivo, tablas e historial
    assert jefe.post("/fuentes/flores/eliminar", follow_redirects=False).status_code == 303
    with engine.connect() as c:
        assert c.execute(text("SELECT to_regclass('estandarizado.flores'), to_regclass('origen.flores')")).one() \
            == (None, None)
        assert c.execute(text("SELECT count(*) FROM meta.runs WHERE source_name = 'flores'")).scalar() == 0
        assert c.execute(text("SELECT (SELECT count(*) FROM meta.calidad_mintic WHERE source_name = 'flores') + "
                              "(SELECT count(*) FROM meta.bitacora WHERE tabla = 'estandarizado.flores')")).scalar() == 0
    assert not (tmp_path / "sources" / "flores.yml").exists()
    assert not (tmp_path / "landing" / "flores.csv").exists()
    app.dependency_overrides.clear()
    get_engine.cache_clear()


def test_edicion_de_un_dataset(engine, tmp_path, monkeypatch):
    """Quitar, renombrar y agregar columnas; agregar registros por archivo y a mano, con y sin llave."""
    from plataforma.web import rutas, tareas

    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", URL_DB)
    monkeypatch.setattr(settings, "sources_dir", tmp_path / "sources")
    monkeypatch.setattr(settings, "landing_dir", tmp_path / "landing")
    get_engine.cache_clear()

    def override():
        with engine.connect() as conn:
            yield conn
    app.dependency_overrides[rutas.conexion] = override
    cli = TestClient(app)
    hx = {"HX-Request": "true"}

    def csv(nombre: str, texto: str) -> Path:
        ruta = tmp_path / nombre
        ruta.write_text(texto, encoding="utf-8")
        return ruta

    def subir(url: str, ruta: Path, **extra):
        with ruta.open("rb") as fh:
            return cli.post(url, files={"archivo": (ruta.name, fh)}, follow_redirects=False, **extra)

    def esperar(fuente: str):
        return tareas.resumen(tareas.esperar(fuente))

    def consulta(sql: str):
        with engine.connect() as c:
            return c.execute(text(sql)).all()

    def columnas(tabla: str) -> list[str]:
        return [r[0] for r in consulta(f"SELECT column_name FROM information_schema.columns "
                                       f"WHERE table_schema = 'estandarizado' AND table_name = '{tabla}' "
                                       "ORDER BY ordinal_position")]

    # ------------------------------------------------------------- dataset con llave
    base = csv("personas.csv", "cedula,nombre,ciudad,edad\n1001,Ana,Tunja,30\n1002,Luis,Duitama,41\n1003,Marta,Sogamoso,25\n")
    assert subir("/cargar/archivo", base, data={"titulo": "Personas"}).headers["location"] == "/cargar/revisar/personas"
    cli.post("/cargar/publicar/personas", data={"llave": "cedula", "obligatorias": ["nombre"]}, follow_redirects=False)
    assert esperar("personas")["filas_publicadas"] == 3
    assert columnas("personas") == ["cedula", "nombre", "ciudad", "edad", "cargado_en", "id_carga"]
    pagina = cli.get("/fuentes/personas/editar").text
    assert "Editar «Personas»" in pagina and "Llave" in pagina and "Agregar columnas desde otro archivo" in pagina
    assert 'href="/fuentes/personas/editar"' in cli.get("/datos/estandarizado/personas").text      # puerta de entrada
    assert 'href="/fuentes/personas/editar"' in cli.get("/salud").text

    # --- quitar, renombrar y describir columnas
    cols = ["cedula", "nombre", "ciudad", "edad"]
    r = cli.post("/fuentes/personas/columnas", follow_redirects=False, data={
        "col": cols, "incluir": ["cedula", "nombre", "edad"], "publicada": ["cedula", "Nombre completo", "ciudad", "edad"],
        "desc": ["", "Nombre de la persona", "", ""]})
    assert r.status_code == 303 and r.headers["location"].endswith("msg=columnas")
    assert columnas("personas") == ["cedula", "nombre_completo", "edad", "cargado_en", "id_carga"]
    assert consulta("SELECT count(*) FROM estandarizado.personas") == [(3,)]
    assert "Nombre de la persona" in consulta(
        "SELECT col_description('estandarizado.personas'::regclass, 2)")[0][0]
    cfg = yaml.safe_load((tmp_path / "sources" / "personas.yml").read_text(encoding="utf-8"))
    assert cfg["exclude_columns"] == ["ciudad"] and cfg["column_names"] == {"nombre": "Nombre completo"}
    assert cli.get("/datos/estandarizado/personas/bitacora", headers=hx).text.count("Columnas quitadas del dataset: ciudad") == 1
    # la llave no se puede quitar y el formulario conserva lo escrito
    r = cli.post("/fuentes/personas/columnas", data={"col": cols, "incluir": ["nombre"], "publicada": cols, "desc": [""] * 4})
    assert r.status_code == 400 and "La llave no se puede quitar: cedula" in r.text
    assert columnas("personas") == ["cedula", "nombre_completo", "edad", "cargado_en", "id_carga"]
    # volver a incluir la columna recupera su dato original
    cli.post("/fuentes/personas/columnas", follow_redirects=False, data={
        "col": cols, "incluir": cols, "publicada": ["cedula", "Nombre completo", "ciudad", "edad"], "desc": [""] * 4})
    assert columnas("personas") == ["cedula", "nombre_completo", "ciudad", "edad", "cargado_en", "id_carga"]
    assert consulta("SELECT ciudad FROM estandarizado.personas WHERE cedula = 1001") == [("Tunja",)]

    # --- agregar registros desde otro archivo: las llaves nuevas se suman y las existentes se actualizan
    mas = csv("mas.csv", "edad,ciudad,nombre,cedula\n42,Duitama,Luis,1002\n33,Paipa,Rosa,1004\n28,Nobsa,Carlos,1005\n")
    assert subir("/fuentes/personas/registros/archivo", mas).headers["location"] == "/cargar/progreso/personas"
    t = esperar("personas")
    assert (t["estado"], t["tipo"], t["cargados"], t["filas_publicadas"]) == ("success", "agregado", 3, 5)
    assert consulta("SELECT edad FROM estandarizado.personas WHERE cedula = 1002") == [(42,)]
    assert columnas("personas") == ["cedula", "nombre_completo", "ciudad", "edad", "cargado_en", "id_carga"]   # mismo orden
    pagina = subir("/fuentes/personas/registros/archivo", csv("mala.csv", "cedula,a,b,c\n1,2,3,4\n"))
    assert pagina.status_code == 400 and "no parece tener la misma estructura" in pagina.text
    pagina = subir("/fuentes/personas/registros/archivo", csv("sinllave.csv", "nombre,ciudad,edad\nZoe,Tunja,20\n"))
    assert pagina.status_code == 400 and "no trae la llave del dataset: cedula" in pagina.text
    assert not list((tmp_path / "landing" / ".agregados").glob("*"))              # los temporales se limpian

    # --- agregar una fila escrita a mano
    formulario = cli.get("/fuentes/personas/filas").text
    assert 'name="v__cedula"' in formulario and "Llave" in formulario and 'name="v__ciudad"' in formulario
    r = cli.post("/fuentes/personas/filas", data={"v__cedula": "1006", "v__nombre": "Pedro", "v__edad": "abc"})
    assert r.status_code == 400 and "«edad» debe ser un número" in r.text and 'value="Pedro"' in r.text
    r = cli.post("/fuentes/personas/filas", follow_redirects=False,
                 data={"v__cedula": "1006", "v__nombre": "Pedro", "v__ciudad": "Tunja", "v__edad": "37"})
    assert r.headers["location"] == "/cargar/progreso/personas"
    assert esperar("personas")["filas_publicadas"] == 6
    assert consulta("SELECT nombre_completo, edad FROM estandarizado.personas WHERE cedula = 1006") == [("Pedro", 37)]
    assert "Agregar otra fila" in cli.get("/cargar/progreso/personas").text

    # --- agregar columnas desde otro archivo, unidas por la llave
    extra = csv("extra.csv", "cedula,salario,cargo\n1001,1500000,Docente\n1002,2100000.5,Rector\n9999,1,Nadie\n")
    assert subir("/fuentes/personas/complementar", extra).headers["location"] == "/cargar/progreso/personas"
    t = esperar("personas")
    assert (t["estado"], t["tipo"], t["columnas_nuevas"], t["filas_publicadas"]) == (
        "success", "complemento", ["cargo", "salario"], 6)
    assert columnas("personas") == ["cedula", "nombre_completo", "ciudad", "edad", "salario", "cargo", "cargado_en", "id_carga"]
    assert consulta("SELECT salario, cargo FROM estandarizado.personas WHERE cedula = 1002") == [(Decimal("2100000.5"), "Rector")]
    assert consulta("SELECT salario FROM estandarizado.personas WHERE cedula = 1003") == [(None,)]
    assert consulta("SELECT count(*) FROM estandarizado.personas WHERE cedula = 9999") == [(0,)]   # sin fila, se ignora
    assert "2 de las 3 llaves del archivo coinciden" in cli.get("/datos/estandarizado/personas/bitacora", headers=hx).text
    pagina = subir("/fuentes/personas/complementar", csv("choque.csv", "cedula,ciudad,otra\n1001,X,1\n"))
    assert pagina.status_code == 400 and "Estas columnas ya existen en el dataset: ciudad" in pagina.text
    assert subir("/fuentes/personas/complementar", csv("nadie.csv", "cedula,hobby\n7777,Ajedrez\n")).status_code == 303
    t = esperar("personas")
    assert "Ninguna fila del archivo coincide con la llave" in t["error"]
    assert "hobby" not in columnas("personas")
    # se puede volver a quitar una columna agregada
    todas = ["cedula", "nombre", "ciudad", "edad", "salario", "cargo"]            # nombres en la fuente
    publicadas = ["cedula", "Nombre completo", "ciudad", "edad", "salario", "cargo"]
    cli.post("/fuentes/personas/columnas", follow_redirects=False, data={
        "col": todas, "incluir": [c for c in todas if c != "cargo"], "publicada": publicadas, "desc": [""] * len(todas)})
    assert "cargo" not in columnas("personas") and "salario" in columnas("personas")

    # --- volver a leer el archivo base conserva lo agregado; la fuente manda sobre las llaves que comparten
    cli.post("/fuentes/personas/actualizar", follow_redirects=False)
    assert esperar("personas")["filas_publicadas"] == 6
    assert consulta("SELECT salario FROM estandarizado.personas WHERE cedula = 1001") == [(Decimal(1500000),)]
    assert consulta("SELECT edad FROM estandarizado.personas WHERE cedula = 1002") == [(41,)]
    assert consulta("SELECT kind, count(*) FROM meta.runs WHERE source_name = 'personas' GROUP BY 1 ORDER BY 1") == [
        ("agregado", 2), ("carga", 2), ("complemento", 1)]       # el complemento sin coincidencias no deja ejecución
    historial = cli.get("/datos/estandarizado/personas/calidad", headers=hx).text
    assert "Registros agregados" in historial and "Columnas agregadas" in historial

    # ------------------------------------------------------------ dataset sin llave
    sub = csv("visitas.csv", "lugar,personas\nA,3\nB,5\nC,2\n")
    subir("/cargar/archivo", sub, data={"titulo": "Visitas"})
    cli.post("/cargar/publicar/visitas", data={"llave": ""}, follow_redirects=False)
    assert esperar("visitas")["filas_publicadas"] == 3
    assert subir("/fuentes/visitas/registros/archivo", csv("visitas2.csv", "lugar,personas\nD,4\nE,6\n")).status_code == 303
    assert esperar("visitas")["filas_publicadas"] == 5                              # sin llave: se suman todas
    cli.post("/fuentes/visitas/actualizar", follow_redirects=False)
    assert esperar("visitas")["filas_publicadas"] == 5                              # releer la fuente no pierde lo agregado
    pagina = subir("/fuentes/visitas/complementar", csv("c.csv", "lugar,x\nA,1\n"))
    assert "necesita una llave" in pagina.text and pagina.status_code == 400
    assert "carga el dataset de nuevo eligiendo una llave" in cli.get("/fuentes/visitas/editar").text

    # ------------------------------------------------------------------ permisos
    monkeypatch.setattr(settings, "acceso", "usuarios")
    lector = TestClient(app, cookies=crear_cuenta(engine, "lectora.personas@prueba.example").cookies)
    jefe = TestClient(app, cookies=crear_cuenta(engine, "jefe.personas@prueba.example", "admin").cookies)
    assert lector.get("/fuentes/personas/editar").status_code == 403
    assert lector.get("/fuentes/personas/filas").status_code == 403
    assert lector.post("/fuentes/personas/columnas", data={"col": cols}).status_code == 403
    assert lector.post("/fuentes/personas/filas", data={"v__cedula": "1"}).status_code == 403
    assert 'href="/fuentes/personas/editar"' not in lector.get("/datos/estandarizado/personas").text
    assert jefe.get("/fuentes/personas/editar").status_code == 200

    for nombre in ("personas", "visitas"):
        assert jefe.post(f"/fuentes/{nombre}/eliminar", follow_redirects=False).status_code == 303
    app.dependency_overrides.clear()
    get_engine.cache_clear()


@respx.mock
def test_traer_mas_registros_de_una_api(engine, tmp_path, monkeypatch):
    """Subir el máximo de registros por carga de una API y volver a cargar."""
    from plataforma.web import rutas, tareas

    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", URL_DB)
    monkeypatch.setattr(settings, "sources_dir", tmp_path / "sources")
    monkeypatch.setattr(settings, "landing_dir", tmp_path / "landing")
    get_engine.cache_clear()
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "api_demo.yml").write_text("""\
name: api_demo
description: API de prueba
type: rest
connection:
  base_url: https://api.test/items
pagination:
  type: offset
  page_size: 2
max_records: 2
primary_key: [id]
""", encoding="utf-8")
    items = [{"id": str(i), "nombre": f"Item {i}"} for i in range(1, 7)]

    def api(request: httpx.Request) -> httpx.Response:
        limite, desde = int(request.url.params["limit"]), int(request.url.params["offset"])
        return httpx.Response(200, json=items[desde:desde + limite])
    respx.get("https://api.test/items").mock(side_effect=api)

    def override():
        with engine.connect() as conn:
            yield conn
    app.dependency_overrides[rutas.conexion] = override
    cli = TestClient(app)

    cli.post("/fuentes/api_demo/actualizar", follow_redirects=False)
    assert tareas.resumen(tareas.esperar("api_demo"))["filas_publicadas"] == 2
    pagina = cli.get("/fuentes/api_demo/editar").text
    assert "Traer más registros de la API" in pagina and 'name="tope"' in pagina and 'min="3"' in pagina
    r = cli.post("/fuentes/api_demo/registros/mas", data={"tope": "2"})
    assert r.status_code == 400 and "mayor que el actual" in r.text
    r = cli.post("/fuentes/api_demo/registros/mas", data={"tope": "5"}, follow_redirects=False)
    assert r.headers["location"] == "/cargar/progreso/api_demo"
    t = tareas.resumen(tareas.esperar("api_demo"))
    assert (t["estado"], t["tipo"], t["filas_publicadas"]) == ("success", "carga", 5)          # las 2 que ya había + 3
    assert yaml.safe_load((tmp_path / "sources" / "api_demo.yml").read_text(encoding="utf-8"))["max_records"] == 5
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM estandarizado.api_demo")).scalar() == 5

    assert cli.post("/fuentes/api_demo/eliminar", follow_redirects=False).status_code == 303
    app.dependency_overrides.clear()
    get_engine.cache_clear()


def test_archivos_de_las_fuentes_en_s3(engine, s3, tmp_path, monkeypatch):
    """Con un bucket configurado, el archivo vive en S3: publicar, releer, reemplazar y eliminar."""
    from plataforma.web import rutas, tareas

    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", URL_DB)
    monkeypatch.setattr(settings, "sources_dir", tmp_path / "sources")
    monkeypatch.setattr(settings, "landing_dir", tmp_path / "landing")
    get_engine.cache_clear()

    def override():
        with engine.connect() as conn:
            yield conn
    app.dependency_overrides[rutas.conexion] = override
    cli = TestClient(app)
    ejemplo = Path(__file__).resolve().parents[1] / "ejemplos" / "iris_excel_colombia.csv"
    uri = "s3://plataforma-test/landing/flores_s3.csv"

    def objeto(bucket="plataforma-test", clave="landing/flores_s3.csv"):
        return s3.get_object(Bucket=bucket, Key=clave)["Body"].read()

    def existe(bucket="plataforma-test", clave="landing/flores_s3.csv"):
        return clave in [o["Key"] for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])]

    def subir(url, ruta, **extra):
        with ruta.open("rb") as fh:
            return cli.post(url, files={"archivo": (ruta.name, fh)}, follow_redirects=False, **extra)

    # --- publicar: el archivo se sube a S3 y la copia local del asistente se borra
    subir("/cargar/archivo", ejemplo, data={"titulo": "Flores s3"})
    assert (tmp_path / "landing" / "flores_s3.csv").exists() and not existe()          # todavía es solo local
    r = cli.post("/cargar/publicar/flores_s3", data={"llave": ""}, follow_redirects=False)
    assert r.headers["location"] == "/cargar/progreso/flores_s3"
    t = tareas.resumen(tareas.esperar("flores_s3"))
    assert (t["estado"], t["cargados"], t["filas_publicadas"]) == ("success", 150, 150)     # la ingesta leyó de S3
    assert objeto() == ejemplo.read_bytes() and not (tmp_path / "landing" / "flores_s3.csv").exists()
    cfg = yaml.safe_load((tmp_path / "sources" / "flores_s3.yml").read_text(encoding="utf-8"))
    assert cfg["connection"]["path"] == uri and cfg["connection"]["options"]["sep"] == ";"

    # --- actualizar vuelve a leer el archivo desde S3
    cli.post("/fuentes/flores_s3/actualizar", follow_redirects=False)
    assert tareas.resumen(tareas.esperar("flores_s3"))["filas_publicadas"] == 150

    # --- reemplazar: sube el nuevo; si es muy grande, o de otro formato, el anterior queda intacto
    nuevo = tmp_path / "otro.csv"
    nuevo.write_bytes(ejemplo.read_bytes().replace(b"setosa", b"SETOSA"))
    assert subir("/fuentes/flores_s3/archivo", nuevo).status_code == 303
    assert tareas.resumen(tareas.esperar("flores_s3"))["filas_publicadas"] == 150
    assert objeto() == nuevo.read_bytes()
    original = objeto()
    monkeypatch.setattr(settings, "max_subida_mb", 0)
    assert subir("/fuentes/flores_s3/archivo", ejemplo).status_code == 413 and objeto() == original
    monkeypatch.setattr(settings, "max_subida_mb", 200)
    xlsx = tmp_path / "datos.xlsx"
    xlsx.write_bytes(b"x")
    assert subir("/fuentes/flores_s3/archivo", xlsx).status_code == 400 and objeto() == original
    assert not list((tmp_path / "landing" / ".subidas").glob("*"))                      # sin temporales

    # --- un bucket que no existe: se explica y no queda configuración a medias
    monkeypatch.setattr(settings, "landing_bucket", "no-existe")
    subir("/cargar/archivo", ejemplo, data={"titulo": "Sin bucket"})
    r = cli.post("/cargar/publicar/sin_bucket", data={"llave": ""})
    assert r.status_code == 400 and "bucket «no-existe» no existe" in r.text
    assert not (tmp_path / "sources" / "sin_bucket.yml").exists()
    assert (tmp_path / "landing" / "sin_bucket.csv").exists()                           # el asistente puede reintentar
    cli.get("/cargar/cancelar/sin_bucket")
    monkeypatch.setattr(settings, "landing_bucket", "plataforma-test")

    # --- una fuente escrita a mano que apunta a otro bucket: se puede leer, pero la web no la toca
    s3.put_object(Bucket="otro-bucket", Key="datos/ajeno.csv", Body=ejemplo.read_bytes())
    (tmp_path / "sources" / "ajena.yml").write_text(
        "name: ajena\ndescription: x\ntype: file\nconnection:\n  path: s3://otro-bucket/datos/ajeno.csv\n"
        "  format: csv\n  options: {sep: ';', decimal: ',', encoding: latin-1}\n", encoding="utf-8")
    cli.post("/fuentes/ajena/actualizar", follow_redirects=False)
    assert tareas.resumen(tareas.esperar("ajena"))["filas_publicadas"] == 150
    assert subir("/fuentes/ajena/archivo", ejemplo).status_code == 400
    assert cli.post("/fuentes/ajena/eliminar", follow_redirects=False).status_code == 303
    assert existe("otro-bucket", "datos/ajeno.csv")                                     # no era de la plataforma

    # --- eliminar la fuente borra su archivo de S3
    assert cli.post("/fuentes/flores_s3/eliminar", follow_redirects=False).status_code == 303
    assert not existe() and not (tmp_path / "sources" / "flores_s3.yml").exists()
    app.dependency_overrides.clear()
    get_engine.cache_clear()


def test_migra_esquemas_con_nombres_antiguos(engine):
    """Una base creada cuando las capas se llamaban bronze/silver/gold se renombra sin perder datos."""
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS origen, estandarizado, analitico CASCADE"))
        c.execute(text("CREATE SCHEMA bronze; CREATE SCHEMA silver; CREATE SCHEMA gold"))
        c.execute(text("CREATE TABLE bronze.vieja AS SELECT 1 AS x"))
    bootstrap(engine)
    bootstrap(engine)                                   # idempotente: la segunda vez no hace nada
    with engine.connect() as c:
        esquemas = set(c.execute(text("SELECT nspname FROM pg_namespace")).scalars())
        assert {"origen", "estandarizado", "analitico"} <= esquemas
        assert not {"bronze", "silver", "gold"} & esquemas
        assert c.execute(text("SELECT x FROM origen.vieja")).scalar() == 1


def test_gobernanza_de_un_dataset(engine, tmp_path, monkeypatch):
    """Seudonimizar y enmascarar al publicar, la clave obligatoria, la pestaña, el tablero y el contrato ODCS."""
    from pydantic import SecretStr

    from plataforma.web import rutas, tareas

    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", URL_DB)
    monkeypatch.setattr(settings, "sources_dir", tmp_path / "sources")
    monkeypatch.setattr(settings, "landing_dir", tmp_path / "landing")
    monkeypatch.setattr(settings, "sal_seudonimos", None)
    get_engine.cache_clear()

    def override():
        with engine.connect() as conn:
            yield conn
    app.dependency_overrides[rutas.conexion] = override
    app.dependency_overrides[db] = override
    cli = TestClient(app)

    def consulta(sql: str):
        with engine.connect() as c:
            return c.execute(text(sql)).all()

    archivo = tmp_path / "clientes.csv"
    archivo.write_text("cedula,celular,ciudad\n1001234567,3001234567,Tunja\n52345678,3109876543,Duitama\n"
                       "1001234567,3001234567,Tunja\n", encoding="utf-8")
    with archivo.open("rb") as fh:
        cli.post("/cargar/archivo", files={"archivo": ("clientes.csv", fh)}, data={"titulo": "Clientes"},
                 follow_redirects=False)
    cli.post("/cargar/publicar/clientes", data={"llave": ""}, follow_redirects=False)
    assert tareas.resumen(tareas.esperar("clientes"))["filas_publicadas"] == 3
    assert consulta("SELECT count(*) FROM estandarizado.clientes WHERE cedula::text = '1001234567'") == [(2,)]

    # el motor MinTIC detectó las cédulas: el tablero lo cuenta y la edición propone seudonimizar
    assert "Datos personales publicados sin tratamiento: cedula" in cli.get("/gobernanza").text
    pagina = cli.get("/fuentes/clientes/editar").text
    assert 'id="gobernanza"' in pagina and "Sugerido" in pagina and "PLATAFORMA_SAL_SEUDONIMOS" in pagina

    formulario = {"owner": "Decanatura", "steward": "Equipo de datos", "purpose": "", "legal_basis": "",
                  "classification": "clasificada", "retention_months": "",
                  "gcol": ["cedula", "celular", "ciudad"], "gnat": ["personal", "personal", "publico"],
                  "gtrat": ["seudonimizar", "enmascarar", "publicar"]}
    # sin la clave secreta no se publica nada y el YAML queda como estaba
    antes = (tmp_path / "sources" / "clientes.yml").read_text(encoding="utf-8")
    r = cli.post("/fuentes/clientes/gobernanza", data=formulario, follow_redirects=False)
    assert r.status_code == 400 and "PLATAFORMA_SAL_SEUDONIMOS" in r.text
    assert (tmp_path / "sources" / "clientes.yml").read_text(encoding="utf-8") == antes
    assert consulta("SELECT count(*) FROM estandarizado.clientes WHERE cedula::text = '1001234567'") == [(2,)]

    monkeypatch.setattr(settings, "sal_seudonimos", SecretStr("sal-de-prueba"))
    r = cli.post("/fuentes/clientes/gobernanza", data=formulario, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("msg=gobernanza#gobernanza")
    filas = consulta("SELECT cedula, celular, ciudad FROM estandarizado.clientes ORDER BY ciudad, cedula")
    assert all(len(c) == 16 and c != "1001234567" for c, _, _ in filas)                 # código, no la cédula
    assert {c for c, _, ciudad in filas if ciudad == "Tunja"} and len({c for c, _, _ in filas}) == 2  # mismo valor, mismo código
    assert {cel for _, cel, _ in filas} == {"***567", "***543"}
    assert consulta("SELECT count(*) FROM origen.clientes WHERE _record->>'cedula' = '1001234567'") == [(2,)]
    comentario = consulta("SELECT col_description('estandarizado.clientes'::regclass, 1)")[0][0]
    assert "seudonimizado" in comentario
    assert any("Gobernanza actualizada" in n for (n,) in consulta("SELECT texto FROM meta.bitacora"))

    # la misma clave da el mismo código al republicar; otra clave da otro
    with engine.connect() as c:
        spec = SourceSpec.model_validate(c.execute(text("SELECT spec FROM meta.sources WHERE name = 'clientes'")).scalar())
    primero = consulta("SELECT cedula FROM estandarizado.clientes ORDER BY cedula")
    publicacion.publicar(engine, spec)
    assert consulta("SELECT cedula FROM estandarizado.clientes ORDER BY cedula") == primero

    # pestaña de la ficha, tablero y contrato
    pestana = cli.get("/datos/estandarizado/clientes/gobernanza", headers={"HX-Request": "true"}).text
    assert "Decanatura" in pestana and "Pública clasificada" in pestana and "origen.clientes" in pestana
    assert "Seudonimizar" in pestana and "contrato.odcs.yaml" in pestana
    tablero = cli.get("/gobernanza").text
    assert "Datos personales publicados sin tratamiento" not in tablero
    contrato = cli.get("/sources/clientes/contrato.odcs.yaml")
    assert contrato.status_code == 200 and "attachment" in contrato.headers["content-disposition"]
    odcs = yaml.safe_load(contrato.text)
    assert odcs["apiVersion"] == "v3.2.0" and odcs["kind"] == "DataContract"
    props = {p["name"]: p for p in odcs["schema"][0]["properties"]}
    assert props["cedula"]["transformLogic"] == "seudonimizar" and props["celular"]["classification"] == "personal"
    assert cli.get("/sources/no_existe/contrato.odcs.yaml").status_code == 404
    app.dependency_overrides.clear()
    get_engine.cache_clear()
