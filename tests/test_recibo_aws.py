"""Recibo de AWS: el registro de cada solicitud a S3, el cálculo por sesión, la conciliación con el log del emulador,
la página (solo administración) y los comandos.

S3 es el simulado en memoria (`moto`, fixture `s3` de conftest) y la base, la temporal de
`PLATAFORMA_TEST_DATABASE_URL`. La sesión del emulador se fija a mano: aquí no hay LocalStack.
"""
import os
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from cuentas import crear_cuenta
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from typer.testing import CliRunner

from plataforma import almacen, costos_aws
from plataforma.api.main import app
from plataforma.cli import app as cli_app
from plataforma.config import get_settings
from plataforma.registry.models import SourceSpec
from plataforma.storage.db import bootstrap, get_engine
from plataforma.web import tareas

URL_DB = os.environ.get("PLATAFORMA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL_DB, reason="define PLATAFORMA_TEST_DATABASE_URL")
INICIO = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
SESION = almacen.SesionEmulador("aaaa1111-sesion-de-prueba", INICIO, "2026.10.7", "http://emulador.prueba:4566")


@pytest.fixture
def base(monkeypatch, tmp_path):
    s = get_settings()
    for campo, valor in (("database_url", URL_DB), ("sources_dir", tmp_path / "sources"),
                         ("landing_dir", tmp_path / "landing")):
        monkeypatch.setattr(s, campo, valor)
    get_engine.cache_clear()
    eng = create_engine(URL_DB)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS origen, estandarizado, analitico, meta, acceso CASCADE"))
    bootstrap(eng)
    yield eng
    get_engine().dispose()
    get_engine.cache_clear()
    eng.dispose()


@pytest.fixture
def emulador(base, s3, monkeypatch):
    """S3 simulado con el registro activo, como si fuera LocalStack en la sesión SESION."""
    monkeypatch.setattr(almacen, "endpoint_emulador", lambda: SESION.endpoint)
    monkeypatch.setattr(almacen, "sesion_emulador", lambda: SESION)
    return base


def usos(eng):
    with eng.connect() as c:
        return [dict(f) for f in c.execute(text(
            "SELECT operacion, clave, fuente, bytes_subida, bytes_bajada, estado, cuenta_id, origen "
            "FROM meta.uso_s3 ORDER BY id")).mappings()]


def archivo(tmp_path, nombre="flores.csv", contenido="a,b\n1,2\n"):
    ruta = tmp_path / nombre
    ruta.write_text(contenido, encoding="utf-8")
    return ruta


# ================================================================================ registro de cada solicitud
def test_anota_cada_llamada_real_con_fuente_bytes_y_estado(emulador, tmp_path):
    ruta = archivo(tmp_path)
    uri = almacen.uri_destino("flores.csv")
    almacen.subir(ruta, uri)
    assert almacen.existe(uri) and not almacen.existe(almacen.uri_destino("no_existe.csv"))
    almacen.descargar(uri, tmp_path / "bajado.csv")
    almacen.borrar(uri)
    filas = usos(emulador)
    assert [f["operacion"] for f in filas] == ["PutObject", "HeadObject", "HeadObject", "HeadObject", "GetObject",
                                               "DeleteObject"]
    put, _, falta, _, get, _ = filas
    assert put["fuente"] == "flores" and put["clave"] == "landing/flores.csv" and put["bytes_subida"] == ruta.stat().st_size
    assert get["bytes_bajada"] == ruta.stat().st_size and falta["estado"] == 404 and falta["fuente"] == "no_existe"
    assert {f["origen"] for f in filas} == {"sistema"} and {f["cuenta_id"] for f in filas} == {None}


def test_anota_quien_origina_y_una_tarea_hereda_a_quien_la_lanzo(emulador, tmp_path):
    with almacen.como("web", cuenta=7):
        almacen.subir(archivo(tmp_path), almacen.uri_destino("flores.csv"))
        carpeta = get_settings().sources_dir
        carpeta.mkdir(parents=True)
        spec = SourceSpec.model_validate({"name": "flores", "type": "file", "description": "x",
                                          "connection": {"path": "x.csv", "format": "csv"}})
        (carpeta / "flores.yml").write_text(yaml.safe_dump(spec.model_dump(mode="json", exclude_unset=True)),
                                            encoding="utf-8")
        assert tareas.lanzar("flores", lambda _eng, _spec: almacen.existe(almacen.uri_destino("flores.csv")))
    tareas.esperar("flores")
    assert [(f["operacion"], f["origen"], f["cuenta_id"]) for f in usos(emulador)] == [
        ("PutObject", "web", 7), ("HeadObject", "tarea", 7)]


def test_si_no_se_puede_anotar_la_operacion_sigue(emulador, tmp_path, monkeypatch):
    def falla(*_a, **_k):
        raise OperationalError("INSERT", {}, Exception("la base no responde"))

    monkeypatch.setattr(almacen, "registrar_uso", falla)
    uri = almacen.uri_destino("flores.csv")
    almacen.subir(archivo(tmp_path), uri)
    assert almacen.existe(uri) and usos(emulador) == []


def test_con_aws_real_no_se_anota_nada(base, s3, tmp_path, monkeypatch):
    monkeypatch.setattr(almacen, "endpoint_emulador", lambda: None)
    almacen.subir(archivo(tmp_path), almacen.uri_destino("flores.csv"))
    assert usos(base) == []


def test_medir_el_bucket_se_anota_como_recibo(emulador, tmp_path):
    almacen.subir(archivo(tmp_path), almacen.uri_destino("flores.csv"))
    assert [o["clave"] for o in almacen.listar_bucket()] == ["landing/flores.csv"]
    assert [(f["operacion"], f["origen"]) for f in usos(emulador)][-1] == ("ListObjectsV2", "recibo")


# ================================================================================ cálculo del recibo
def sembrar(eng, filas, sesion=SESION, inicio=INICIO):
    with eng.begin() as c:
        c.execute(text("INSERT INTO meta.sesiones_emulador (id, inicio, version, endpoint, bucket) "
                       "VALUES (:i, :n, 'v', 'e', 'plataforma-test') ON CONFLICT DO NOTHING"),
                  {"i": sesion.id if hasattr(sesion, "id") else sesion, "n": inicio})
        for momento, op, clave, sub, baj, estado, cuenta, origen in filas:
            c.execute(text("""
                INSERT INTO meta.uso_s3 (momento, sesion, operacion, clave, fuente, bytes_subida, bytes_bajada, estado,
                                         cuenta_id, origen)
                VALUES (:m, :s, :op, :k, :f, :sub, :baj, :e, :c, :o)
            """), {"m": momento, "s": sesion.id if hasattr(sesion, "id") else sesion, "op": op, "k": clave,
                   "f": almacen.fuente_de(clave), "sub": sub, "baj": baj, "e": estado, "c": cuenta, "o": origen})


MB = 1024**2


def test_el_recibo_valora_cada_concepto_y_el_detalle_suma_el_total(base):
    ana = crear_cuenta(base, "ana@prueba.example", "admin", nombre="Ana Admin")
    h = INICIO + timedelta(minutes=5)
    sembrar(base, [
        (h, "PutObject", "landing/flores.csv", 10 * MB, None, 200, ana.id, "web"),
        (h, "HeadObject", "landing/flores.csv", None, None, 200, ana.id, "tarea"),
        (h, "GetObject", "landing/flores.csv", None, 10 * MB, 200, ana.id, "tarea"),
        (h, "PutObject", "landing/visitas.csv", 2 * MB, None, 200, None, "cli"),
        (h, "DeleteObject", "landing/visitas.csv", None, None, 204, None, "cli"),
        (h, "HeadObject", "landing/nada.csv", None, None, 404, None, "sistema"),
        (h, "ListObjectsV2", None, None, None, 200, ana.id, "recibo"),             # medir no se cobra
    ])
    with base.connect() as c:
        r = costos_aws.recibo(c, SESION.id, ahora=INICIO + timedelta(hours=73))
        dentro = costos_aws.recibo(c, SESION.id, fuera_de_aws=False, ahora=INICIO + timedelta(hours=73))
    assert r.en_curso and r.horas == 73 and r.no_cobradas == 1 and r.errores == 1
    assert r.almacenado == 10 * MB                                                  # visitas se borró
    esperado = costos_aws.calcular(costos_aws.TARIFAS["us-east-1"], put_list=2, get=3, gratis=1,
                                   gb_almacenados=10 / 1024 * 73 / 730, gb_salida=10 / 1024)
    assert [(c.clave, c.cantidad, c.costo) for c in r.conceptos] == [(c.clave, c.cantidad, c.costo) for c in esperado]
    assert r.total == pytest.approx(costos_aws.total(esperado))
    assert sum(f.costo for f in r.por_fuente) == pytest.approx(r.total)
    assert {f.nombre: f.solicitudes for f in r.por_fuente} == {"flores": 3, "visitas": 2, "nada": 1}
    assert {(p.nombre, p.detalle): p.solicitudes for p in r.por_persona} == {
        ("Ana Admin", "web"): 1, ("Ana Admin", "tarea"): 2, ("Sistema", "cli"): 2, ("Sistema", "sistema"): 1}
    sao = {t.region: v for t, v in r.otras_regiones}["sa-east-1"]
    assert sao > r.total
    assert next(c for c in dentro.conceptos if c.clave == "salida").cantidad == 0


def test_una_sesion_termina_cuando_empieza_la_siguiente(base):
    sembrar(base, [(INICIO + timedelta(minutes=1), "PutObject", "landing/a.csv", 10, None, 200, None, "web")])
    siguiente = almacen.SesionEmulador("bbbb2222-otra", INICIO + timedelta(hours=2), "v", "e")
    sembrar(base, [], sesion=siguiente, inicio=siguiente.inicio)
    with base.connect() as c:
        s = {x["id"]: x for x in costos_aws.sesiones(c)}
    assert not s[SESION.id]["en_curso"] and s[SESION.id]["fin"] == siguiente.inicio and s[siguiente.id]["en_curso"]


# ================================================================================ conciliación con el log
def linea(hora, op, estado=200):
    return (f"{hora.strftime('%Y-%m-%dT%H:%M:%S')}.123456789Z 2026-11-27  INFO --- [et.reactor-0] "
            f"localstack.request.aws     : AWS s3.{op} => {estado}")


def test_la_conciliacion_reparte_por_sesion_y_compara(base):
    h = INICIO + timedelta(minutes=3)
    sembrar(base, [(h, "PutObject", "landing/a.csv", 10, None, 200, None, "web"),
                   (h, "GetObject", "landing/a.csv", None, 10, 200, None, "web")])
    log = "\n".join([linea(INICIO - timedelta(hours=1), "CreateBucket"),       # antes de la primera sesión
                     "una línea cualquiera del emulador", linea(h, "PutObject"), linea(h, "GetObject")])
    with base.begin() as c:
        resultado = costos_aws.conciliar(c, log)
    assert resultado == {"sin_sesion": 1, SESION.id: 2}
    with base.connect() as c:
        assert costos_aws.recibo(c, SESION.id).coincide is True
    with base.begin() as c:                                              # el script de arranque creó el bucket
        costos_aws.conciliar(c, log + "\n" + linea(INICIO + timedelta(seconds=2), "CreateBucket"))
    with base.connect() as c:
        r = costos_aws.recibo(c, SESION.id)
    assert r.coincide is False
    assert {x.operacion: (x.servicio, x.emulador) for x in r.conciliacion} == {
        "PutObject": (1, 1), "GetObject": (1, 1), "CreateBucket": (0, 1)}


def test_sin_conciliar_el_recibo_lo_dice(base):
    sembrar(base, [(INICIO, "PutObject", "landing/a.csv", 10, None, 200, None, "web")])
    with base.connect() as c:
        r = costos_aws.recibo(c, SESION.id)
    assert r.coincide is None and r.conciliacion[0].emulador is None


# ================================================================================ página y comandos
def test_la_pagina_es_solo_para_administracion_y_escapa_lo_que_viene_del_bucket(base, monkeypatch):
    monkeypatch.setattr(get_settings(), "acceso", "usuarios")
    sembrar(base, [(INICIO, "PutObject", "landing/<img src=x onerror=alert(1)>.csv", 10, None, 200, None, "web")])
    admin = TestClient(app, cookies=crear_cuenta(base, "admin@prueba.example", "admin").cookies)
    lectora = TestClient(app, cookies=crear_cuenta(base, "lectora@prueba.example").cookies)
    assert lectora.get("/recibo-aws").status_code == 403
    assert lectora.get(f"/recibo-aws/{SESION.id}").status_code == 403
    lista = admin.get("/recibo-aws")
    assert lista.status_code == 200 and f"N.º {SESION.id[:8]}" in lista.text
    pagina = admin.get(f"/recibo-aws/{SESION.id}", params={"region": "sa-east-1"})
    assert pagina.status_code == 200 and "São Paulo (sa-east-1)" in pagina.text and "Sin conciliar" in pagina.text
    assert "<img src=x onerror=alert(1)>" not in pagina.text and "&lt;img src=x onerror=alert(1)&gt;" in pagina.text
    assert "data-imprimir" in pagina.text
    assert admin.get("/recibo-aws/no-existe").status_code == 404


def test_comandos_del_recibo(base, tmp_path):
    h = INICIO + timedelta(minutes=3)
    sembrar(base, [(h, "PutObject", "landing/a.csv", 10, None, 200, None, "web")])
    log = tmp_path / "localstack.log"
    log.write_text(linea(h, "PutObject") + "\n", encoding="utf-8")
    ejecutar = CliRunner().invoke
    r = ejecutar(cli_app, ["recibo-aws", "conciliar", "--logs", str(log), "--endpoint", "http://127.0.0.1:9"])
    assert r.exit_code == 0 and f"sesión {SESION.id[:8]}: 1 solicitud" in r.output, r.output
    r = ejecutar(cli_app, ["recibo-aws", "sesiones"])
    assert SESION.id[:8] in r.output and "coincide" in r.output
    r = ejecutar(cli_app, ["recibo-aws", "ver", SESION.id[:6]])
    assert r.exit_code == 0 and "Total estimado" in r.output and "coincide con el log" in r.output
    assert ejecutar(cli_app, ["recibo-aws", "ver", "zzzz"]).exit_code == 1
