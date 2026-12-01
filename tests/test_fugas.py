"""Fugas de datos personales y exposición del servicio.

Los valores son sintéticos. Se busca cada valor protegido en todo lo que responde la web y la API
(recorriendo `app.routes`, así una ruta nueva también se revisa), en las herramientas MCP y en todo lo
que puede leer un usuario de `crear-lector`. No basta con mirar la tabla publicada.
"""
import hashlib
import os

import pandas as pd
import pytest
import yaml
from cuentas import Cuenta, crear_cuenta
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url, text
from typer.testing import CliRunner

from plataforma import publicacion
from plataforma.api.main import app
from plataforma.cli import app as cli_app
from plataforma.config import get_settings
from plataforma.ingestion.engine import run_source
from plataforma.quality.mintic.modelos import MetadatosDCAT
from plataforma.quality.mintic.reglas.pii import datos_personales
from plataforma.registry.models import SourceSpec
from plataforma.seguridad import intentos_clave
from plataforma.storage.db import bootstrap, get_engine

URL_DB = os.environ.get("PLATAFORMA_TEST_DATABASE_URL")
con_base = pytest.mark.skipif(not URL_DB, reason="define PLATAFORMA_TEST_DATABASE_URL")

LECTOR, CLAVE = "lector_fugas", "clave-de-prueba"
# Las cuentas de la web y la API: una estudiante con permiso de API y un administrador. Las crea el fixture `publicado`
# con los textos legales ya aceptados; sin eso la web redirige a /aceptar y la prueba dejaría de revisar las páginas.
CUENTAS: dict[str, Cuenta] = {}


def cliente(quien: str) -> TestClient:
    c = CUENTAS[quien]
    return TestClient(app, cookies=c.cookies, headers=c.cabeceras, raise_server_exceptions=False)


CEDULAS = (900000101, 900000203, 900000307)
CELULARES = ("3000000411", "3000000522", "3000000633")
A_MANO = ("900000409", "3000000744")
EN_CUARENTENA = ("900000511", "3000000855")
PROTEGIDOS = [str(c) for c in CEDULAS] + list(CELULARES) + [*A_MANO, *EN_CUARENTENA]
REGISTROS = [{"cedula": c, "celular": t, "ciudad": ciudad, "monto": monto}
             for c, t, ciudad, monto in zip(CEDULAS, CELULARES, ("Tunja", "Duitama", "Paipa"), (10, 20, 30), strict=True)]
SPEC = SourceSpec.model_validate({
    "name": "fuga_clientes", "description": "Clientes sintéticos", "type": "file", "owner": "Pruebas",
    "connection": {"path": "no-se-lee.csv", "format": "csv"}, "primary_key": ["cedula"],
    "governance": {"columns": {"cedula": {"classification": "personal", "treatment": "seudonimizar"},
                               "celular": {"classification": "personal", "treatment": "enmascarar"}}}})


# ------------------------------------------------------------------ sin base de datos
def test_la_sal_no_viaja_dentro_de_la_sentencia_sql(monkeypatch):
    from pydantic import SecretStr

    monkeypatch.setattr(get_settings(), "sal_seudonimos", SecretStr("sal-que-no-debe-verse"))
    assert "sal-que-no-debe-verse" not in publicacion._expresion("cedula", "numeric", "seudonimizar").as_string(None)


@pytest.mark.parametrize("columna", ["nombre_usuario", "front_interno", "front_constructora", "front_regional",
                                     "abogado_preliminar", "abogado_legalizadora", "analista_seguimiento_asignado"])
def test_detecta_nombres_de_funcionarios(columna):
    df = pd.DataFrame({columna: ["Zulema Quimbaya Prueba", "Evaristo Tibaduiza Prueba"]})
    assert [h.columna for h in datos_personales(df, MetadatosDCAT())] == [columna]


@pytest.mark.parametrize("columna, valores", [
    ("cantidad_usuarios", [12, 30]), ("tipo_usuario", ["Régimen contributivo", "Régimen subsidiado"]),
    ("area_responsable", ["Secretaría de Hacienda", "Ministerio de Educación"]), ("proyecto", ["Altos del Parque"] * 2)])
def test_no_confunde_otras_columnas_con_nombres(columna, valores):
    assert datos_personales(pd.DataFrame({columna: valores}), MetadatosDCAT()) == []


def test_sin_configuracion_de_acceso_el_servicio_queda_cerrado(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "acceso", type(s).model_fields["acceso"].default)       # el valor por defecto: cuentas
    monkeypatch.setattr(s, "api_keys", "clave-compartida")                          # ya no abre nada
    cli = TestClient(app, raise_server_exceptions=False)
    assert cli.get("/datasets", headers={"X-API-Key": "clave-compartida"}).status_code == 401
    assert cli.get("/datasets").status_code == 401
    assert cli.get("/cargar", follow_redirects=False).status_code == 303


@pytest.mark.parametrize("cabeceras", [{"Origin": "https://sitio-ajeno.example"}, {"Origin": "null"},
                                       {"Sec-Fetch-Site": "cross-site"}])
def test_rechaza_escrituras_desde_otro_sitio(cabeceras):
    assert TestClient(app).post("/ingresar", data={"clave": "x"}, headers=cabeceras).status_code == 403


def test_rechaza_cancelar_una_carga_desde_otro_sitio():
    r = TestClient(app).get("/cargar/cancelar/no_existe", headers={"Sec-Fetch-Site": "cross-site"},
                            follow_redirects=False)
    assert r.status_code == 403


def test_en_modo_abierto_no_acepta_otro_nombre_de_servidor():
    """Un dominio ajeno que resuelve a 127.0.0.1 (DNS rebinding) no debe poder usar la plataforma."""
    assert TestClient(app).get("/health", headers={"Host": "ajeno.example:8000"}).status_code == 403


# ------------------------------------------------------------------ con base de datos
@pytest.fixture
def publicado(monkeypatch, tmp_path):
    from pydantic import SecretStr

    s = get_settings()
    for campo, valor in (("database_url", URL_DB), ("acceso", "usuarios"),
                         ("sal_seudonimos", SecretStr("sal-de-prueba-fugas")), ("sources_dir", tmp_path),
                         ("landing_dir", tmp_path)):
        monkeypatch.setattr(s, campo, valor)
    get_engine.cache_clear()
    intentos_clave.reiniciar()
    eng = create_engine(URL_DB)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS origen, estandarizado, analitico, meta, acceso CASCADE"))
    bootstrap(eng)
    CUENTAS.clear()
    CUENTAS["lector"] = crear_cuenta(eng, "estudiante@prueba.example", "usuario", ("api",), "estudiante")
    CUENTAS["admin"] = crear_cuenta(eng, "admin@prueba.example", "admin")
    r = run_source(eng, SPEC, records=REGISTROS)
    assert r.status.startswith("success") and r.publish_error is None
    otros_caminos(eng, tmp_path)
    res = CliRunner().invoke(cli_app, ["crear-lector", LECTOR, "--clave", CLAVE])
    assert res.exit_code == 0, res.output
    yield eng
    get_engine().dispose()
    get_engine.cache_clear()
    with eng.begin() as c:
        c.execute(text(f"DROP OWNED BY {LECTOR}"))
        c.execute(text(f"DROP ROLE {LECTOR}"))
    eng.dispose()


def otros_caminos(engine, carpeta):
    """Una fila escrita a mano y una carga en cuarentena también dejan rastro: bitácora, calidad, ejecuciones."""
    from plataforma.web import tareas

    datos = SPEC.model_dump(mode="json", exclude_unset=True)
    (carpeta / f"{SPEC.name}.yml").write_text(yaml.safe_dump(datos), encoding="utf-8")
    r = TestClient(app).post(f"/fuentes/{SPEC.name}/filas", follow_redirects=False, cookies=CUENTAS["admin"].cookies,
                             data={"v__cedula": A_MANO[0], "v__celular": A_MANO[1], "v__ciudad": "Tunja", "v__monto": "20"})
    assert r.status_code == 303
    tareas.esperar(SPEC.name)
    regla = {"column": "ciudad", "rule": "in_set", "values": ["Tunja"], "severity": "error"}
    cuarentena = SourceSpec.model_validate(datos | {"contract": {"checks": [regla]}})
    fila = {"cedula": int(EN_CUARENTENA[0]), "celular": EN_CUARENTENA[1], "ciudad": "Otra", "monto": 20}
    assert run_source(engine, cuarentena, records=[fila], kind="agregado").status == "failed_quality"


def filtrados(cuerpo: str) -> list[str]:
    return [v for v in PROTEGIDOS if v in cuerpo]


def rutas_get(rutas):
    for r in rutas:
        if isinstance(r, APIRoute) and "GET" in r.methods:
            yield r.path
        elif getattr(r, "original_router", None):
            yield from rutas_get(r.original_router.routes)


def direcciones(engine):
    from plataforma.web.rutas import PESTANAS

    with engine.connect() as c:
        corridas = [str(r) for r in c.execute(text("SELECT run_id FROM meta.runs")).scalars()]
        nota = str(c.execute(text("SELECT id FROM meta.bitacora LIMIT 1")).scalar())
    for ruta in rutas_get(app.routes):
        if ruta == "/salir":
            continue
        for p, v in (("{name}", SPEC.name), ("{nombre}", SPEC.name), ("{layer}", "estandarizado"),
                     ("{capa}", "estandarizado"), ("{nota_id}", nota), ("{token}", "enlace-que-no-existe"),
                     ("{sesion}", "sesion-que-no-existe")):
            ruta = ruta.replace(p, v)
        if "{run_id}" in ruta:
            yield from (ruta.replace("{run_id}", r) for r in corridas)
        elif "{pestana}" in ruta:
            yield from (ruta.replace("{pestana}", p) for p in PESTANAS)
        elif "{column}" in ruta:
            yield from (ruta.replace("{column}", c) for c in ("cedula", "celular", "monto"))
        else:
            assert "{" not in ruta, f"ruta nueva sin datos de prueba: {ruta}"
            yield ruta


@con_base
@pytest.mark.parametrize("quien", ["lector", "admin"])
def test_ninguna_respuesta_de_web_ni_api_trae_un_valor_protegido(publicado, quien):
    cli = cliente(quien)
    urls = list(direcciones(publicado))
    assert len(urls) > 25
    fugas = {u: f for u in urls if (f := filtrados(cli.get(u).text))}
    assert fugas == {}


@con_base
@pytest.mark.parametrize("quien", ["lector", "admin"])
def test_ninguna_respuesta_trae_contrasenas_codigos_ni_claves(publicado, quien):
    with publicado.connect() as c:
        huellas = list(c.execute(text("SELECT clave_huella FROM acceso.usuarios")).scalars())
    secretos = [*huellas, "scrypt$", *(x.token for x in CUENTAS.values()), *(x.api for x in CUENTAS.values() if x.api)]
    cli = cliente(quien)
    fugas = {}
    for u in direcciones(publicado):
        cuerpo = cli.get(u).text
        if f := [s[:10] for s in secretos if s in cuerpo]:
            fugas[u] = f
    assert fugas == {}


@con_base
def test_la_base_guarda_solo_huellas_de_codigos_y_claves(publicado):
    with publicado.connect() as c:
        volcado = "\n".join(c.execute(text("SELECT t::text FROM acceso.sesiones t")).scalars())
        volcado += "\n".join(c.execute(text("SELECT t::text FROM acceso.claves_api t")).scalars())
        volcado += "\n".join(c.execute(text("SELECT t::text FROM acceso.auditoria t")).scalars())
    for x in CUENTAS.values():
        assert x.token not in volcado and (x.api is None or x.api not in volcado)


@con_base
def test_un_lector_sql_no_lee_valores_protegidos(publicado):
    lector = create_engine(make_url(URL_DB).set(username=LECTOR, password=CLAVE))
    fugas = {}
    with lector.connect() as c:
        legibles = c.execute(text("""
            SELECT quote_ident(n.nspname) || '.' || quote_ident(r.relname)
            FROM pg_class r JOIN pg_namespace n ON n.oid = r.relnamespace
            WHERE r.relkind IN ('r', 'v', 'm', 'p')
              AND n.nspname IN ('origen', 'estandarizado', 'analitico', 'meta', 'acceso', 'public')
              AND has_schema_privilege(n.oid, 'USAGE') AND has_table_privilege(r.oid, 'SELECT')""")).scalars().all()
        for t in legibles:
            cuerpo = "\n".join(c.execute(text(f"SELECT t::text FROM {t} t")).scalars())
            if f := filtrados(cuerpo):
                fugas[t] = f
    lector.dispose()
    assert "estandarizado.fuga_clientes" in legibles
    assert fugas == {}
    assert [t for t in legibles if t.startswith("meta.")] == ["meta.v_catalogo"]
    assert [t for t in legibles if t.startswith("acceso.")] == []          # ni cuentas, ni sesiones, ni claves


@con_base
def test_mcp_no_entrega_valores_protegidos(publicado, monkeypatch):
    pytest.importorskip("mcp")
    from plataforma import mcp_server as m

    url = make_url(URL_DB).set(username=LECTOR, password=CLAVE).render_as_string(hide_password=False)
    monkeypatch.setattr(get_settings(), "mcp_database_url", url)
    get_engine.cache_clear()
    salidas = [m.listar_fuentes(), m.describir_fuente(SPEC.name), m.listar_datasets(),
               m.describir_dataset("estandarizado", SPEC.name), m.consultar_dataset("estandarizado", SPEC.name),
               m.consulta_sql("SELECT * FROM meta.column_profiles")]
    get_engine(url).dispose()
    assert [f for s in salidas if (f := filtrados(s))] == []
    assert SPEC.name in salidas[0] and SPEC.name in salidas[1]


@con_base
@pytest.mark.parametrize("url", [None, "principal"])
def test_mcp_no_funciona_con_la_conexion_principal(publicado, monkeypatch, url):
    pytest.importorskip("mcp")
    from plataforma import mcp_server as m

    monkeypatch.setattr(get_settings(), "mcp_database_url", URL_DB if url else None)
    salida = m.consulta_sql("SELECT * FROM origen.fuga_clientes")
    assert "crear-lector" in salida and filtrados(salida) == []


@con_base
def test_los_perfiles_de_columnas_protegidas_solo_guardan_conteos(publicado):
    with publicado.connect() as c:
        filas = {f.column_name: f for f in c.execute(text(
            "SELECT * FROM meta.column_profiles p JOIN meta.runs r USING (run_id) WHERE r.kind = 'carga'"))}
    for col in ("cedula", "celular"):
        f = filas[col]
        assert (f.min_value, f.max_value, f.mean, f.std, f.p50) == (None, None, None, None, None)
        assert (f.n, f.n_distinct) == (3, 3)
    assert filas["monto"].p50 == 20


@con_base
def test_los_perfiles_viejos_se_ocultan_al_leerlos(publicado):
    """Los perfiles guardados antes de la corrección siguen en la base hasta que se limpien."""
    with publicado.begin() as c:
        c.execute(text("UPDATE meta.column_profiles SET min_value = :a, max_value = :b, p50 = :m "
                       "WHERE column_name = 'cedula'"),
                  {"a": str(CEDULAS[0]), "b": str(CEDULAS[2]), "m": CEDULAS[1]})
    for quien in ("lector", "admin"):
        cli = cliente(quien)
        for u in (f"/sources/{SPEC.name}", f"/sources/{SPEC.name}/profile-history/cedula", "/salud"):
            assert filtrados(cli.get(u).text) == [], u


@con_base
def test_los_perfiles_son_solo_para_administracion(publicado):
    ruta = f"/sources/{SPEC.name}/profile-history/monto"
    assert TestClient(app).get(ruta, headers=CUENTAS["lector"].cabeceras).status_code == 403
    assert TestClient(app).get(ruta, headers=CUENTAS["admin"].cabeceras).status_code == 200
    lector = TestClient(app).get(f"/sources/{SPEC.name}", headers=CUENTAS["lector"].cabeceras).json()
    assert lector["last_profile"] == []


@con_base
def test_una_politica_sobre_una_tabla_de_dbt_no_cuenta_como_aplicada(publicado):
    with publicado.begin() as c:
        c.execute(text("UPDATE meta.construcciones SET construida_por = 'dbt' WHERE tabla = :t"),
                  {"t": f"estandarizado.{SPEC.name}"})
    from plataforma.web import datos

    with publicado.connect() as c:
        r = next(x["r"] for x in datos.tablero_gobernanza(c)["revisiones"] if x["r"].fuente == SPEC.name)
    assert r.tratadas == [] and "cedula" in r.personales_expuestas


@con_base
def test_los_errores_de_base_no_incluyen_los_parametros(publicado):
    from sqlalchemy.exc import DBAPIError

    with get_engine(URL_DB).connect() as c, pytest.raises(DBAPIError) as e:
        c.execute(text("SELECT CAST(:v AS text), 1/0"), {"v": str(CEDULAS[0])})
    assert str(CEDULAS[0]) not in str(e.value)


@con_base
def test_el_seudonimo_no_cambio_al_sacar_la_sal_de_la_sentencia(publicado):
    """Debe dar el mismo código que la versión anterior; si no, republicar cambiaría los códigos ya entregados."""
    esperados = {hashlib.sha256(f"sal-de-prueba-fugas:{v}".encode()).hexdigest()[:16] for v in (*CEDULAS, A_MANO[0])}
    with publicado.connect() as c:
        assert set(c.execute(text("SELECT cedula FROM estandarizado.fuga_clientes")).scalars()) == esperados


@con_base
def test_una_publicacion_fallida_no_revela_la_sal_ni_los_valores(publicado):
    with publicado.begin() as c:
        c.execute(text("DROP FUNCTION meta.a_numero(text) CASCADE"))      # la sentencia falla y queda en el log
    r = run_source(publicado, SPEC, records=REGISTROS)
    assert r.publish_error and "sal-de-prueba-fugas" not in r.publish_error and filtrados(r.publish_error) == []


@con_base
def test_una_fuente_deshabilitada_no_se_vuelve_a_publicar(publicado):
    """Retirar una copia que revierte seudónimos debe ser firme: «Actualizar datos» no la republica."""
    retirada = SourceSpec.model_validate(SPEC.model_dump(mode="json", exclude_unset=True) | {"enabled": False})
    publicacion.despublicar(publicado, SPEC.name)
    r = run_source(publicado, retirada, records=REGISTROS)
    assert r.published is None
    with publicado.connect() as c:
        assert c.execute(text("SELECT to_regclass('estandarizado.fuga_clientes')")).scalar() is None
    from plataforma.web import datos

    with publicado.connect() as c:        # ni cuenta en el tablero como datos personales publicados
        assert [x for x in datos.tablero_gobernanza(c)["revisiones"] if x["r"].fuente == SPEC.name] == []
