"""Capa legal: textos versionados, aceptación explícita, cookies, formularios y verificación.

Las pruebas sin base de datos cubren las reglas y la verificación contra el código real. Las que usan base de datos
(`PLATAFORMA_TEST_DATABASE_URL`) comprueban el registro de aceptaciones y los formularios de punta a punta.
"""
import dataclasses
import os
from types import SimpleNamespace

import pytest
import yaml
from cuentas import CLAVE, crear_cuenta
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from typer.testing import CliRunner

from plataforma import cumplimiento, titulares, usuarios
from plataforma.api.main import app
from plataforma.cli import app as cli_app
from plataforma.config import get_settings
from plataforma.cumplimiento import DOCUMENTOS
from plataforma.ingestion.engine import run_source
from plataforma.registry.models import SourceSpec
from plataforma.seguridad import intentos_clave
from plataforma.storage.db import bootstrap, get_engine
from plataforma.web import rutas, tareas

URL_DB = os.environ.get("PLATAFORMA_TEST_DATABASE_URL")
con_base = pytest.mark.skipif(not URL_DB, reason="define PLATAFORMA_TEST_DATABASE_URL")
CASILLAS = {"acepto_terminos": "1", "acepto_datos": "1"}
RESPONSABLE = {"legal_responsable": "Universidad de Prueba", "legal_area": "Oficina de Datos",
               "legal_direccion": "Calle 1 # 2-3, Bogotá", "legal_correo": "datos@prueba.example",
               "legal_telefono": "601 000 0000"}


@pytest.fixture
def responsable_definido(monkeypatch):
    for campo, valor in RESPONSABLE.items():
        monkeypatch.setattr(get_settings(), campo, valor)


def nivel(hallazgos, codigo):
    return next(h.nivel for h in hallazgos if h.codigo == codigo)


# ============================================================================ textos versionados
@pytest.mark.parametrize("clave", list(DOCUMENTOS))
def test_el_texto_legal_coincide_con_su_version(clave):
    """Si esta prueba falla, editaste un texto legal: sube su `version` en cumplimiento.DOCUMENTOS y copia aquí la
    huella nueva. Así nadie acepta un texto distinto del que se le mostró."""
    d = DOCUMENTOS[clave]
    assert cumplimiento.huella_texto(d) == d.sha256, f"huella nueva de {clave}: {cumplimiento.huella_texto(d)}"


def test_las_versiones_son_fechas_y_la_de_cookies_solo_informa():
    assert all(len(d.version) == 10 and d.version[4] == "-" for d in DOCUMENTOS.values())
    assert [d.clave for d in cumplimiento.aceptables()] == ["terminos", "privacidad"]


# ====================================================================== sujeto y sesión
def test_el_sujeto_es_el_numero_de_la_cuenta_y_no_su_correo():
    u = usuarios.Usuario(id=12, correo="ana@prueba.example", nombre="Ana", rol="usuario", vinculo="otro",
                         estado="activa")
    assert u.sujeto == "u12" and usuarios.LOCAL.sujeto == "local"


def peticion():
    return SimpleNamespace(cookies={}, url=SimpleNamespace(path="/salud", query="p=2"), state=SimpleNamespace())


@pytest.fixture
def con_cuentas(monkeypatch):
    monkeypatch.setattr(get_settings(), "acceso", "usuarios")
    intentos_clave.reiniciar()


def test_una_sesion_sin_aceptacion_va_a_la_pantalla_de_aceptar(con_cuentas, monkeypatch):
    cuenta = usuarios.Usuario(id=3, correo="a@prueba.example", nombre="A", rol="usuario", vinculo="otro",
                              estado="activa")
    acepto = {"valor": False}
    monkeypatch.setattr(rutas, "_acepto", lambda _r, _u: acepto["valor"])
    monkeypatch.setattr(rutas, "usuario_actual", lambda _r: None)
    with pytest.raises(rutas.RequiereIngreso):
        rutas.sesion(peticion())
    monkeypatch.setattr(rutas, "usuario_actual", lambda _r: cuenta)
    with pytest.raises(rutas.RequiereAceptacion) as e:
        rutas.sesion(peticion())
    assert e.value.destino == "/salud?p=2"
    acepto["valor"] = True
    assert rutas.sesion(peticion()) is True


def test_en_modo_local_no_se_pide_aceptar_al_entrar():
    assert rutas.sesion(peticion()) is False


# ================================================================================= páginas legales
def test_los_textos_son_publicos_y_muestran_su_version(con_cuentas, responsable_definido):
    cli = TestClient(app)
    for ruta, doc in (("/terminos", "terminos"), ("/privacidad", "privacidad"), ("/cookies", "cookies")):
        r = cli.get(ruta, follow_redirects=False)
        assert r.status_code == 200, ruta
        assert f"Versión <b>{DOCUMENTOS[doc].version}</b>" in r.text
        assert RESPONSABLE["legal_correo"] in r.text


def test_la_politica_dice_lo_que_el_codigo_hace(responsable_definido):
    texto = TestClient(app).get("/privacidad").text
    assert RESPONSABLE["legal_responsable"] in texto and RESPONSABLE["legal_direccion"] in texto
    assert RESPONSABLE["legal_telefono"] in texto and "[por definir]" not in texto
    assert f"{cumplimiento.SESION_DIAS} días" in texto and f"{cumplimiento.PRUEBAS_ANIOS} años" in texto
    assert "Superintendencia de Industria y Comercio" in texto and "10 días hábiles" in texto
    assert "15 días hábiles" in texto
    cookies = TestClient(app).get("/cookies").text
    assert all(a.nombre in cookies for a in cumplimiento.ALMACENAMIENTO)
    assert "cdn.jsdelivr.net" in cookies                                       # el único tercero que carga /docs


def test_sin_responsable_configurado_el_texto_lo_marca_pendiente(monkeypatch):
    for campo in ("legal_correo", "legal_direccion", "legal_telefono"):
        monkeypatch.setattr(get_settings(), campo, "")
    assert "[por definir]" in TestClient(app).get("/terminos").text
    assert cumplimiento.responsable().faltantes == [
        "PLATAFORMA_LEGAL_DIRECCION", "PLATAFORMA_LEGAL_CORREO", "PLATAFORMA_LEGAL_TELEFONO"]


# ============================================================================ solicitud de cuenta con casillas
DATOS_REGISTRO = {"nombre": "Ana Prueba", "correo": "ana.prueba@prueba.example", "vinculo": "estudiante",
                  "curso": "Consultoría 2026-II", "clave": "una frase larga de prueba",
                  "confirmar": "una frase larga de prueba"}


@pytest.mark.parametrize("casillas", [{}, {"acepto_terminos": "1"}, {"acepto_datos": "1"}])
def test_la_solicitud_de_cuenta_exige_las_dos_casillas(con_cuentas, casillas):
    r = TestClient(app).post("/registro", data=DATOS_REGISTRO | casillas, follow_redirects=False)
    assert r.status_code == 400 and "marca las dos casillas" in r.text
    assert "set-cookie" not in r.headers
    assert DATOS_REGISTRO["clave"] not in r.text and DATOS_REGISTRO["correo"] in r.text   # la contraseña no vuelve


def test_ninguna_cookie_pide_consentimiento_previo():
    assert not any(a.requiere_consentimiento for a in cumplimiento.ALMACENAMIENTO)
    assert {a.nombre for a in cumplimiento.ALMACENAMIENTO if a.tipo == "cookie"} == {cumplimiento.COOKIE_SESION}


# ================================================================================== verificación
def test_la_verificacion_pasa_con_el_codigo_actual(responsable_definido):
    h = cumplimiento.verificar()
    assert [x for x in h if x.nivel == "error"] == []
    assert nivel(h, "consentimiento_cookies") == "ok" and nivel(h, "formularios") == "ok"
    assert {x.codigo for x in h if x.nivel == "manual"} == {"juridica", "rnbd", "transmision", "licencia"}


def test_el_responsable_sin_definir_es_un_error(monkeypatch):
    monkeypatch.setattr(get_settings(), "legal_correo", "")
    assert nivel(cumplimiento.verificar(), "responsable") == "error"


def con_archivo_extra(monkeypatch, ruta, contenido):
    original = cumplimiento._archivos_web

    def archivos(*carpetas, sufijos):
        propio = any(ruta.startswith(f"{c}/") for c in carpetas)
        return original(*carpetas, sufijos=sufijos) | ({ruta: contenido} if propio else {})

    monkeypatch.setattr(cumplimiento, "_archivos_web", archivos)


@pytest.mark.parametrize("contenido", [
    'localStorage.setItem("visitante", "1")', "document.cookie = 'a=1'", "sessionStorage.setItem('x', 1)",
    '<script src="/static/gtag/js?id=G-1"></script>gtag("config", "G-1")', "fbq('init', '123')"])
def test_detecta_almacenamiento_o_rastreo_que_no_esta_declarado(monkeypatch, contenido):
    con_archivo_extra(monkeypatch, "static/js/nuevo.js", contenido)
    assert nivel(cumplimiento._verificar_almacenamiento(), "almacenamiento") == "error"


def test_una_cookie_analitica_exige_un_mecanismo_de_consentimiento(monkeypatch):
    analitica = cumplimiento.Almacenamiento("_ga", "cookie", "analitica", "medir visitas", "id", "2 años", "Google",
                                            "al cargar")
    monkeypatch.setattr(cumplimiento, "ALMACENAMIENTO", (*cumplimiento.ALMACENAMIENTO, analitica))
    assert analitica.requiere_consentimiento
    assert nivel(cumplimiento._verificar_almacenamiento(), "consentimiento_cookies") == "error"


def test_la_preferencia_de_tema_no_requiere_consentimiento():
    tema = next(a for a in cumplimiento.ALMACENAMIENTO if a.nombre == "tema")
    assert tema.categoria == "preferencia" and not tema.personal and not tema.requiere_consentimiento


def test_detecta_un_recurso_de_un_tercero_no_declarado(monkeypatch):
    con_archivo_extra(monkeypatch, "templates/nuevo.html", '<script src="https://cdn.rastreo.example/t.js"></script>')
    h = cumplimiento._verificar_terceros()
    assert nivel(h, "recursos_externos") == "error"
    assert "cdn.rastreo.example" in next(x.detalle for x in h if x.codigo == "recursos_externos")


_ORIGINAL = cumplimiento.formularios_en_plantillas


def test_detecta_un_formulario_nuevo_sin_clasificar(monkeypatch):
    reales = [dict(f) for f in _ORIGINAL()]
    reales.append({"plantilla": "nuevo.html", "accion": "/algo", "campos": {"titulo"}, "casillas": False})
    monkeypatch.setattr(cumplimiento, "formularios_en_plantillas", lambda: reales)
    detalle = next(h.detalle for h in cumplimiento._verificar_formularios() if h.codigo == "formularios")
    assert "nuevo.html /algo: formulario sin clasificar" in detalle


def test_detecta_un_campo_personal_sin_declarar_y_casillas_que_faltan(monkeypatch):
    reales = [dict(f) for f in _ORIGINAL()]
    bit = next(f for f in reales if f["plantilla"] == "_pestana_bitacora.html")
    bit["campos"] = bit["campos"] | {"telefono"}
    bit["casillas"] = False
    monkeypatch.setattr(cumplimiento, "formularios_en_plantillas", lambda: reales)
    detalle = next(h.detalle for h in cumplimiento._verificar_formularios() if h.codigo == "formularios")
    assert "«telefono»" in detalle and "debe llevar las dos casillas" in detalle


def test_los_formularios_con_datos_personales_llevan_las_casillas():
    reales = {(f["plantilla"], f["accion"]): f for f in _ORIGINAL()}
    for f in cumplimiento.FORMULARIOS:
        assert (f.plantilla, f.accion) in reales, f
        assert reales[(f.plantilla, f.accion)]["casillas"] == f.casillas, f
    sin = [f for f in cumplimiento.FORMULARIOS if f.personales and not f.casillas]
    assert {f.accion for f in sin} == {"/ingresar", "/restablecer/*", "/cuenta/clave", "/fuentes/*/gobernanza"}
    assert all(f.sin_casillas for f in sin)
    assert next(f for f in cumplimiento.FORMULARIOS if f.accion == "/registro").casillas


# ==================================================================== base de datos: registro y flujos
SPEC = SourceSpec.model_validate({
    "name": "demo_legal", "description": "Datos de prueba", "type": "file", "owner": "Zulema Quimbaya",
    "connection": {"path": "no-se-lee.csv", "format": "csv"}, "primary_key": ["id"],
    "governance": {"steward": "Evaristo Tibaduiza"},
    "metadata": {"contact_email": "zulema.quimbaya@prueba.example", "publisher": "Entidad de prueba"}})
REGISTROS = [{"id": 1, "x": 10}, {"id": 2, "x": 20}]


@pytest.fixture
def base(monkeypatch, tmp_path, con_cuentas, responsable_definido):
    s = get_settings()
    monkeypatch.setattr(s, "database_url", URL_DB)
    monkeypatch.setattr(s, "sources_dir", tmp_path / "sources")
    monkeypatch.setattr(s, "landing_dir", tmp_path / "landing")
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
def publicado(base, tmp_path):
    (tmp_path / "sources").mkdir()
    datos = SPEC.model_dump(mode="json", exclude_unset=True)
    (tmp_path / "sources" / f"{SPEC.name}.yml").write_text(yaml.safe_dump(datos, allow_unicode=True), encoding="utf-8")
    assert run_source(base, SPEC, records=REGISTROS).status.startswith("success")
    return base


def ingresar(eng, correo="lectora@prueba.example", rol="usuario", nombre=None, aceptar=True):
    """Crea la cuenta e ingresa por el formulario, como una persona."""
    cuenta = crear_cuenta(eng, correo, rol, nombre=nombre, aceptar=aceptar)
    cli = TestClient(app)
    r = cli.post("/ingresar", data={"correo": correo, "clave": CLAVE}, follow_redirects=False)
    assert r.status_code == 303 and "error" not in r.headers["location"], r.text
    return cli, cuenta


def filas(eng, sql="SELECT sujeto, documento, version, accion, contexto FROM meta.aceptaciones ORDER BY id"):
    with eng.connect() as c:
        return [tuple(f) for f in c.execute(text(sql))]


@con_base
def test_el_registro_de_aceptaciones_solo_admite_inserciones(base):
    with base.begin() as c:
        cumplimiento.registrar(c, "huella-1", "ingreso")
    with base.connect() as c:
        assert cumplimiento.acepto_en_base(c, "huella-1")
    for sentencia in ("UPDATE meta.aceptaciones SET sujeto = 'otro'", "DELETE FROM meta.aceptaciones",
                      "TRUNCATE meta.aceptaciones"):
        with pytest.raises(DBAPIError, match="solo admite inserciones"), base.begin() as c:
            c.execute(text(sentencia))
    assert len(filas(base)) == 2                                               # uno por cada texto aceptado


@con_base
def test_se_guarda_una_copia_del_texto_aceptado(base):
    with base.begin() as c:
        cumplimiento.registrar(c, "huella-1", "ingreso")
    guardado = {(d, v): (h, t) for d, v, h, t in filas(base, "SELECT documento, version, sha256, texto "
                                                       "FROM meta.documentos_legales")}
    for d in cumplimiento.aceptables():
        sha, texto = guardado[(d.clave, d.version)]
        assert sha == d.sha256 and texto == cumplimiento.texto_fuente(d)


@con_base
def test_la_revocacion_deja_constancia_y_se_vuelve_a_pedir(base):
    with base.begin() as c:
        cumplimiento.registrar(c, "huella-1", "ingreso")
        cumplimiento.registrar(c, "huella-1", "revocacion", accion="revocar")
    with base.connect() as c:
        assert not cumplimiento.acepto_en_base(c, "huella-1")
        assert cumplimiento.estado(c, "huella-1")["terminos"]["accion"] == "revocar"
        assert not cumplimiento.acepto_en_base(c, "nunca-acepto")


@con_base
def test_la_solicitud_registra_la_aceptacion_sin_guardar_la_contrasena(base):
    r = TestClient(app).post("/registro", data=DATOS_REGISTRO | CASILLAS)
    assert r.status_code == 200 and "Recibimos tu solicitud" in r.text
    with base.connect() as c:
        uid = c.execute(text("SELECT id FROM acceso.usuarios")).scalar_one()
        volcado = "\n".join(c.execute(text("SELECT t::text FROM meta.aceptaciones t")).scalars())
        cuentas = "\n".join(c.execute(text("SELECT t::text FROM acceso.usuarios t")).scalars())
    assert filas(base) == [(f"u{uid}", d, DOCUMENTOS[d].version, "aceptar", "registro")
                           for d in ("terminos", "privacidad")]
    assert DATOS_REGISTRO["correo"] not in volcado                           # el registro de pruebas no lleva el correo
    assert DATOS_REGISTRO["clave"] not in cuentas and "scrypt$" in cuentas   # solo la huella de la contraseña


@con_base
def test_las_cookies_que_se_envian_estan_declaradas(base):
    crear_cuenta(base, "ana@prueba.example")
    r = TestClient(app).post("/ingresar", data={"correo": "ana@prueba.example", "clave": CLAVE}, follow_redirects=False)
    assert r.status_code == 303
    enviadas = r.headers.get_list("set-cookie")
    assert {c.split("=", 1)[0] for c in enviadas} == {a.nombre for a in cumplimiento.ALMACENAMIENTO if a.tipo == "cookie"}
    for c in enviadas:
        assert "httponly" in c.lower() and "samesite=strict" in c.lower()
        assert f"Max-Age={60 * 60 * get_settings().sesion_horas}" in c and CLAVE not in c


@con_base
def test_la_sesion_se_usa_hasta_que_cambia_una_version(base, monkeypatch):
    cli, _ = ingresar(base)
    assert cli.get("/terminos").status_code == 200 and cli.get("/explorar", follow_redirects=False).status_code == 200
    nueva = dict(DOCUMENTOS, privacidad=dataclasses.replace(DOCUMENTOS["privacidad"], version="2099-01-01",
                                                            cambios="Se agregó un tercero."))
    monkeypatch.setattr(cumplimiento, "DOCUMENTOS", nueva)
    r = cli.get("/explorar", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/aceptar?siguiente=")
    assert cli.get("/explorar", headers={"HX-Request": "true"}).headers["HX-Redirect"].startswith("/aceptar")
    pantalla = cli.get("/aceptar?siguiente=/explorar")
    assert pantalla.status_code == 200 and "Se agregó un tercero." in pantalla.text
    assert pantalla.text.count('type="checkbox"') == 2
    assert cli.post("/aceptar", data={"siguiente": "/explorar", "acepto_datos": "1"}).status_code == 400
    r = cli.post("/aceptar", data={"siguiente": "/explorar"} | CASILLAS, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/explorar"
    assert cli.get("/explorar", follow_redirects=False).status_code == 200
    ultimas = filas(base)[-2:]
    assert [(f[1], f[2], f[4]) for f in ultimas] == [("terminos", DOCUMENTOS["terminos"].version, "actualizacion"),
                                                    ("privacidad", "2099-01-01", "actualizacion")]


@con_base
def test_revocar_cierra_la_sesion_y_deja_constancia(base):
    cli, _ = ingresar(base)
    assert "Revocar mi autorización" in cli.get("/privacidad").text
    r = cli.post("/privacidad/revocar", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/ingresar?revocada=1"
    assert filas(base)[-1][3:] == ("revocar", "revocacion")
    assert cli.get("/explorar", follow_redirects=False).headers["location"].startswith("/ingresar")
    assert "Registramos la revocación" in cli.get("/ingresar?revocada=1").text
    assert "Revocar mi autorización" not in cli.get("/privacidad").text       # sin sesión no hay botón


@con_base
def test_revocar_sin_sesion_pide_ingresar(base):
    r = TestClient(app).post("/privacidad/revocar", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/ingresar")
    assert filas(base) == []


@con_base
def test_la_bitacora_exige_las_dos_casillas_y_registra_cual_aceptaste(publicado):
    cli, cuenta = ingresar(publicado, "ana@prueba.example", "admin", nombre="Ana Prueba")
    nota = {"categoria": "datos", "texto": "Nota de prueba."}
    ruta = f"/datos/estandarizado/{SPEC.name}/bitacora"
    assert 'name="acepto_terminos"' in cli.get(ruta, headers={"HX-Request": "true"}).text
    for casillas in ({}, {"acepto_terminos": "1"}, {"acepto_datos": "1"}):
        r = cli.post(ruta, data=nota | casillas, headers={"HX-Request": "true"})
        assert "marca las dos casillas" in r.text
    assert filas(publicado, "SELECT 1 FROM meta.bitacora WHERE autor = 'Ana Prueba'") == []
    antes = len(filas(publicado))
    r = cli.post(ruta, data=nota | CASILLAS, headers={"HX-Request": "true"})
    assert "Nota de prueba." in r.text and "marca las dos casillas" not in r.text
    nuevas = filas(publicado)[antes:]
    assert [(f[0], f[4]) for f in nuevas] == [(f"u{cuenta.id}", "bitacora.nota")] * 2
    n = filas(publicado, "SELECT id FROM meta.bitacora WHERE autor = 'Ana Prueba'")[0][0]   # el autor es la cuenta
    edicion = {"categoria": "datos", "autor": "Otro nombre", "texto": "Corregida."}      # un autor escrito se ignora
    assert "marca las dos casillas" in cli.post(f"/bitacora/nota/{n}", data=edicion, headers={"HX-Request": "true"}).text
    assert "Corregida." in cli.post(f"/bitacora/nota/{n}", data=edicion | CASILLAS, headers={"HX-Request": "true"}).text
    assert filas(publicado)[-1][4] == "bitacora.edicion"
    assert filas(publicado, f"SELECT autor FROM meta.bitacora WHERE id = {n}") == [("Ana Prueba",)]


@con_base
def test_en_modo_local_las_notas_tambien_piden_las_casillas(publicado, monkeypatch):
    monkeypatch.setattr(get_settings(), "acceso", "abierto_local")
    monkeypatch.setattr(get_settings(), "api_keys", "")
    monkeypatch.setattr(get_settings(), "admin_keys", "")
    cli = TestClient(app)
    ruta = f"/datos/estandarizado/{SPEC.name}/bitacora"
    nota = {"categoria": "datos", "texto": "Local."}
    assert "marca las dos casillas" in cli.post(ruta, data=nota).text
    assert "Local." in cli.post(ruta, data=nota | CASILLAS).text
    assert {f[0] for f in filas(publicado)} == {"local"}
    assert filas(publicado, "SELECT autor FROM meta.bitacora WHERE NOT automatica") == [(usuarios.LOCAL.nombre,)]


def pendiente(nombre):
    from plataforma.web import carga

    landing = get_settings().landing_dir
    carga._rutas()
    (landing / f"{nombre}.csv").write_text("id,x\n1,10\n2,20\n", encoding="utf-8")
    carga._guardar_pendiente({"nombre": nombre, "titulo": nombre, "descripcion": "", "etiquetas": [], "tipo": "file",
                              "archivo": f"{nombre}.csv", "formato": "csv", "opciones": {"sep": ",", "encoding": "utf-8"}})


@con_base
def test_publicar_pide_las_casillas_solo_si_hay_un_correo(base):
    cli, _ = ingresar(base, "admin@prueba.example", "admin")
    pendiente("con_correo")
    pendiente("sin_correo")
    base_form = {"llave": "", "col": ["id", "x"], "desc": ["", ""]}
    r = cli.post("/cargar/publicar/con_correo", data=base_form | {"correo": "datos@prueba.example"})
    assert r.status_code == 400 and "marca las dos casillas" in r.text
    assert not (get_settings().sources_dir / "con_correo.yml").exists()
    antes = len(filas(base))
    r = cli.post("/cargar/publicar/sin_correo", data=base_form, follow_redirects=False)       # sin dato personal
    assert r.status_code == 303 and len(filas(base)) == antes
    r = cli.post("/cargar/publicar/con_correo", data=base_form | {"correo": "datos@prueba.example"} | CASILLAS,
                 follow_redirects=False)
    assert r.status_code == 303
    assert [f[4] for f in filas(base)[antes:]] == ["publicar.correo"] * 2
    for n in ("con_correo", "sin_correo"):
        tareas.esperar(n)
    assert "contact_email" in (get_settings().sources_dir / "con_correo.yml").read_text(encoding="utf-8")


@con_base
def test_atender_a_un_titular_corrige_las_notas_y_los_contactos(publicado, tmp_path):
    ruta = f"/datos/estandarizado/{SPEC.name}/bitacora"
    for correo, autor in (("zulema.q@prueba.example", "Zulema Quimbaya Prueba"), ("otra@prueba.example", "Otra Persona")):
        cli, _ = ingresar(publicado, correo, "admin", nombre=autor)
        cli.post(ruta, data={"categoria": "datos", "texto": "Una nota."} | CASILLAS)
    carpeta = tmp_path / "sources"
    with publicado.connect() as c:
        encontrado = titulares.buscar(c, carpeta, "quimbaya")
    assert [n["autor"] for n in encontrado.notas_autor] == ["Zulema Quimbaya Prueba"]
    assert encontrado.fuentes == [{"fuente": SPEC.name, "campos": ["owner", "contact_email"]}]
    assert [x["correo"] for x in encontrado.cuentas] == ["zulema.q@prueba.example"]
    assert encontrado.cuentas_a_borrar == []                 # por nombre no se borra una cuenta: podría ser otra persona
    antes = len(filas(publicado))
    with publicado.begin() as c:
        titulares.suprimir(c, carpeta, "quimbaya")
    autores = [f[0] for f in filas(publicado, "SELECT autor FROM meta.bitacora WHERE NOT automatica ORDER BY id")]
    assert autores == [titulares.RETIRADO, "Otra Persona"]
    datos = yaml.safe_load((carpeta / f"{SPEC.name}.yml").read_text(encoding="utf-8"))
    assert "owner" not in datos and "contact_email" not in datos["metadata"]
    assert datos["governance"]["steward"] == "Evaristo Tibaduiza" and datos["metadata"]["publisher"]   # el resto queda
    assert len(filas(publicado)) == antes                                                          # la prueba no se toca
    with publicado.connect() as c:
        quedan = titulares.buscar(c, carpeta, "quimbaya")
    assert not (quedan.notas_autor or quedan.fuentes) and len(quedan.cuentas) == 1
    with publicado.begin() as c:                              # con el correo exacto sí se borra la cuenta
        titulares.suprimir(c, carpeta, "zulema.q@prueba.example")
    with publicado.connect() as c:
        assert titulares.buscar(c, carpeta, "quimbaya").vacia()
        assert usuarios.por_correo(c, "zulema.q@prueba.example") is None
    assert len(filas(publicado)) == antes


def test_una_busqueda_muy_corta_no_alcanza_a_otras_personas():
    with pytest.raises(titulares.BusquedaMuyCorta):
        titulares.buscar(None, None, "ana")


@con_base
def test_comandos_de_cumplimiento_y_de_titulares(publicado, tmp_path):
    ejecutar = CliRunner().invoke
    r = ejecutar(cli_app, ["cumplimiento"])
    assert r.exit_code == 0, r.output
    assert "por decidir una persona" in r.output and "Revisión jurídica" in r.output
    r = ejecutar(cli_app, ["titular", "buscar", "quimbaya"])
    assert r.exit_code == 0 and SPEC.name in r.output
    r = ejecutar(cli_app, ["titular", "suprimir", "quimbaya"])
    assert "No se cambió nada" in r.output and "Repite el comando con --si" in r.output
    assert "Zulema" in (tmp_path / "sources" / f"{SPEC.name}.yml").read_text(encoding="utf-8")
    assert ejecutar(cli_app, ["titular", "suprimir", "qui", "--si"]).exit_code == 1
    r = ejecutar(cli_app, ["titular", "suprimir", "quimbaya", "--si"])
    assert r.exit_code == 0 and "Se retiró" in r.output
    r = ejecutar(cli_app, ["titular", "buscar", "quimbaya"])
    assert "Sin coincidencias" in r.output


@con_base
def test_el_comando_de_cumplimiento_falla_si_falta_el_responsable(publicado, monkeypatch):
    monkeypatch.setattr(get_settings(), "legal_correo", "")
    r = CliRunner().invoke(cli_app, ["cumplimiento"])
    assert r.exit_code == 1 and "Faltan datos del responsable" in r.output and "PLATAFORMA_LEGAL_CORREO" in r.output


@con_base
def test_la_verificacion_detecta_un_texto_cambiado_sin_subir_la_version(publicado):
    with publicado.begin() as c:
        cumplimiento.registrar(c, "huella-1", "ingreso")
        c.execute(text("UPDATE meta.documentos_legales SET sha256 = 'otro' WHERE documento = 'terminos'"))
    with publicado.connect() as c:
        h = cumplimiento.verificar(c)
    assert nivel(h, "aceptaciones") == "error"
