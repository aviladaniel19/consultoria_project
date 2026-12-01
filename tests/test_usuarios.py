"""Cuentas, roles, sesiones y claves personales de la API.

Sin base de datos: contraseñas, la regla de permisos (`usuarios.puede`) y que cada ruta declare quién puede usarla.
Con base de datos (`PLATAFORMA_TEST_DATABASE_URL`): registro con aprobación, ingreso, sesiones, enlaces, claves, el
permiso de docente y los comandos.
"""
import os

import pytest
from cuentas import CLAVE, crear_cuenta
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

from plataforma import usuarios
from plataforma.api import main
from plataforma.api.main import app
from plataforma.cli import app as cli_app
from plataforma.config import get_settings
from plataforma.seguridad import intentos_clave
from plataforma.storage.db import bootstrap, get_engine
from plataforma.usuarios import Usuario, puede
from plataforma.web import rutas
from plataforma.web import usuarios as web_usuarios

URL_DB = os.environ.get("PLATAFORMA_TEST_DATABASE_URL")
con_base = pytest.mark.skipif(not URL_DB, reason="define PLATAFORMA_TEST_DATABASE_URL")
CASILLAS = {"acepto_terminos": "1", "acepto_datos": "1"}


def u(id, rol="usuario", vinculo="otro", estado="activa", permisos=(), aprobada_por=None):
    return Usuario(id=id, correo=f"c{id}@prueba.example", nombre=f"C{id}", rol=rol, vinculo=vinculo, estado=estado,
                   permisos=frozenset(permisos), aprobada_por=aprobada_por)


SUPER, SUPER2, ADMIN, ADMIN2 = u(1, "superadmin"), u(2, "superadmin"), u(3, "admin"), u(4, "admin")
DOCENTE, DOCENTE2 = u(5, vinculo="docente", permisos={"docente"}), u(6, vinculo="docente", permisos={"docente"})
ESTUDIANTE = u(7, vinculo="estudiante", aprobada_por=5)
DE_OTRO_DOCENTE = u(8, vinculo="estudiante", aprobada_por=6)
PENDIENTE_EST, PENDIENTE_DOC = u(9, vinculo="estudiante", estado="pendiente"), u(10, vinculo="docente", estado="pendiente")
USUARIO = u(11)


# ================================================================================ contraseñas
def test_la_huella_de_la_contrasena_guarda_sus_parametros_y_una_sal():
    h1, h2 = usuarios.huella_clave("frase larga de prueba"), usuarios.huella_clave("frase larga de prueba")
    assert h1 != h2 and h1.startswith("scrypt$10$8$1$") and "frase" not in h1
    assert usuarios.verificar_clave("frase larga de prueba", h1)
    assert not usuarios.verificar_clave("frase larga de prueba!", h1)
    assert not usuarios.verificar_clave("x", "no-es-una-huella") and not usuarios.verificar_clave("x", "md5$a$b$c$d$e")


@pytest.mark.parametrize("clave, correo, valida", [
    ("corta", "", False), ("a" * 129, "", False), ("aaaaaaaaaaaaaaaa", "", False),
    ("ana.prueba-2026!", "ana.prueba@prueba.example", False), ("una frase larga de prueba", "ana@prueba.example", True)])
def test_reglas_de_la_contrasena(clave, correo, valida):
    assert (usuarios.validar_clave(clave, correo) is None) == valida


# ================================================================================ quién puede qué
def test_nadie_actua_sobre_si_mismo_y_una_cuenta_inactiva_no_puede_nada():
    for actor in (SUPER, ADMIN, DOCENTE):
        assert not any(puede(actor, a, actor, "usuario") for a in usuarios.ACCIONES)
    inactivo = u(20, "superadmin", estado="desactivada")
    assert not puede(inactivo, "ver_usuarios") and not puede(inactivo, "desactivar", USUARIO)
    assert not puede(None, "ver_usuarios")


def test_un_administrador_gestiona_todo_menos_a_los_superadministradores():
    assert puede(ADMIN, "desactivar", ADMIN2) and puede(ADMIN, "rol", USUARIO, "admin")
    assert puede(ADMIN, "rol", ADMIN2, "usuario") and puede(ADMIN, "aprobar", PENDIENTE_DOC, "admin")
    assert puede(ADMIN, "permiso_docente", USUARIO) and puede(ADMIN, "auditoria")
    assert not puede(ADMIN, "rol", USUARIO, "superadmin")                     # no crea superadministradores
    assert not puede(ADMIN, "aprobar", PENDIENTE_DOC, "superadmin")
    assert not any(puede(ADMIN, a, SUPER, "usuario") for a in usuarios.ACCIONES)  # ni toca a uno
    assert puede(SUPER, "rol", ADMIN, "superadmin") and puede(SUPER, "desactivar", SUPER2)


def test_el_docente_aprueba_estudiantes_y_decide_su_permiso_de_api():
    assert puede(DOCENTE, "ver_usuarios") and not puede(DOCENTE, "auditoria")
    assert puede(DOCENTE, "aprobar", PENDIENTE_EST) and puede(DOCENTE, "rechazar", PENDIENTE_EST)
    assert not puede(DOCENTE, "aprobar", PENDIENTE_EST, "admin")             # no vuelve administrador a nadie
    assert not puede(DOCENTE, "aprobar", PENDIENTE_DOC)                      # ni aprueba a otros docentes
    assert not puede(DOCENTE, "aprobar", u(21, vinculo="otro", estado="pendiente"))
    assert puede(DOCENTE, "permiso_api", ESTUDIANTE) and puede(DOCENTE, "permiso_api", DE_OTRO_DOCENTE)
    assert puede(DOCENTE, "desactivar", ESTUDIANTE) and puede(DOCENTE, "restablecer", ESTUDIANTE)
    assert not puede(DOCENTE, "desactivar", DE_OTRO_DOCENTE)                 # solo a los que aprobó
    assert not puede(DOCENTE, "permiso_api", DOCENTE2) and not puede(DOCENTE, "rol", ESTUDIANTE, "admin")
    assert not puede(ADMIN, "permiso_api", DOCENTE)                          # ya la usa por ser docente
    assert not puede(DOCENTE, "permiso_docente", ESTUDIANTE)


def test_sin_el_permiso_de_docente_un_usuario_final_no_gestiona_nada():
    sin_permiso = u(22, vinculo="docente")
    assert not puede(sin_permiso, "ver_usuarios") and not puede(sin_permiso, "aprobar", PENDIENTE_EST)
    assert not puede(USUARIO, "permiso_api", ESTUDIANTE)


def test_quien_usa_la_api():
    assert not USUARIO.usa_api and not ESTUDIANTE.usa_api and DOCENTE.usa_api and ADMIN.usa_api
    assert u(23, vinculo="estudiante", permisos={"api"}).usa_api


# ================================================================================ cada ruta declara quién la usa
PUBLICAS = {"/health", "/ingresar", "/registro", "/restablecer/{token}", "/terminos", "/privacidad", "/cookies",
            "/aceptar", "/privacidad/revocar", "/salir", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
DE_CADA_CUENTA = {"/cuenta", "/cuenta/clave", "/cuenta/claves-api", "/cuenta/claves-api/{clave_id}/revocar",
                  "/cuenta/sesiones/cerrar"}


def _dependencias(dependant):
    for d in dependant.dependencies:
        yield d.call
        yield from _dependencias(d)


def _rutas(lista):
    for r in lista:
        if isinstance(r, APIRoute):
            yield r
        elif getattr(r, "original_router", None):
            yield from _rutas(r.original_router.routes)


def test_cada_ruta_declara_quien_puede_usarla():
    """Una ruta nueva sin declarar su permiso hace fallar esta prueba."""
    sin_declarar, escrituras_sin_rol = [], []
    for r in _rutas(app.routes):
        deps = set(_dependencias(r.dependant))
        guardias = deps & {rutas.sesion, rutas.admin, rutas.gestion_cuentas, main.require_key}
        if r.path in PUBLICAS:
            continue
        if not guardias:
            sin_declarar.append(r.path)
        escribe = bool(r.methods & {"POST", "PUT", "PATCH", "DELETE"})
        if escribe and r.path not in DE_CADA_CUENTA and not deps & {rutas.admin, rutas.gestion_cuentas}:
            escrituras_sin_rol.append(f"{sorted(r.methods)} {r.path}")
    assert sin_declarar == []
    assert escrituras_sin_rol == []            # toda escritura sobre datos o cuentas exige administración o gestión


def test_las_rutas_de_cuentas_exigen_gestion():
    por_ruta = {(r.path, tuple(sorted(r.methods))): set(_dependencias(r.dependant)) for r in _rutas(app.routes)}
    for (ruta, _), deps in por_ruta.items():
        if ruta.startswith("/usuarios"):
            assert rutas.gestion_cuentas in deps, ruta


# ================================================================================ con base de datos
@pytest.fixture
def base(monkeypatch, tmp_path):
    s = get_settings()
    for campo, valor in (("database_url", URL_DB), ("acceso", "usuarios"), ("sources_dir", tmp_path),
                         ("landing_dir", tmp_path)):
        monkeypatch.setattr(s, campo, valor)
    get_engine.cache_clear()
    intentos_clave.reiniciar()
    eng = create_engine(URL_DB)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS origen, estandarizado, analitico, meta, acceso CASCADE"))
    bootstrap(eng)
    yield eng
    get_engine().dispose()
    get_engine.cache_clear()
    eng.dispose()


def entrar(correo, clave=CLAVE):
    cli = TestClient(app)
    r = cli.post("/ingresar", data={"correo": correo, "clave": clave}, follow_redirects=False)
    return cli, r


def cuenta(eng, correo):
    with eng.connect() as c:
        return usuarios.por_correo(c, correo)


REGISTRO = {"nombre": "Estudiante Prueba", "correo": "estudiante@prueba.example", "vinculo": "estudiante",
            "curso": "Consultoría 2026-II", "clave": "una frase larga de prueba", "confirmar": "una frase larga de prueba"}


@con_base
def test_una_solicitud_espera_la_aprobacion_y_luego_entra(base):
    crear_cuenta(base, "super@prueba.example", "superadmin")
    r = TestClient(app).post("/registro", data=REGISTRO | CASILLAS)
    assert r.status_code == 200 and "Recibimos tu solicitud" in r.text
    _, r = entrar(REGISTRO["correo"], REGISTRO["clave"])
    assert "error=1" in r.headers["location"]                                # pendiente: el mismo error genérico
    nueva = cuenta(base, REGISTRO["correo"])
    assert nueva.estado == "pendiente" and nueva.curso == "Consultoría 2026-II"
    jefe = TestClient(app, cookies=crear_cuenta(base, "admin@prueba.example", "admin").cookies)
    assert REGISTRO["correo"] in jefe.get("/usuarios").text
    r = jefe.post(f"/usuarios/{nueva.id}", data={"accion": "aprobar"}, follow_redirects=False)
    assert r.status_code == 303
    cli, r = entrar(REGISTRO["correo"], REGISTRO["clave"])
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert cli.get("/explorar", follow_redirects=False).status_code == 200     # aceptó los textos al registrarse
    assert cli.get("/cargar").status_code == 403 and cli.get("/usuarios").status_code == 403


@con_base
def test_un_correo_ya_registrado_recibe_la_misma_respuesta(base):
    crear_cuenta(base, REGISTRO["correo"])
    r = TestClient(app).post("/registro", data=REGISTRO | CASILLAS)
    assert r.status_code == 200 and "Recibimos tu solicitud" in r.text
    with base.connect() as c:
        assert c.execute(text("SELECT count(*) FROM acceso.usuarios")).scalar() == 1


@con_base
def test_solo_se_aceptan_los_dominios_configurados(base, monkeypatch):
    monkeypatch.setattr(get_settings(), "dominios_registro", "usta.edu.co, usantotomas.edu.co")
    r = TestClient(app).post("/registro", data=REGISTRO | CASILLAS)
    assert r.status_code == 400 and "@usta.edu.co" in r.text
    r = TestClient(app).post("/registro", data=REGISTRO | CASILLAS | {"correo": "ana@usta.edu.co"})
    assert r.status_code == 200


@con_base
def test_la_cuenta_se_bloquea_tras_diez_intentos(base):
    crear_cuenta(base, "ana@prueba.example")
    with base.begin() as c:
        for _ in range(usuarios.MAX_INTENTOS):
            assert usuarios.autenticar(c, "ana@prueba.example", "mala") is None
        assert usuarios.autenticar(c, "ana@prueba.example", CLAVE) is None      # bloqueada, aunque sea la correcta
        c.execute(text("UPDATE acceso.usuarios SET bloqueada_hasta = now() - interval '1 second'"))
        assert usuarios.autenticar(c, "ANA@prueba.example ", CLAVE) is not None  # pasa el bloqueo; sin distinguir mayúsculas
        assert usuarios.autenticar(c, "nadie@prueba.example", CLAVE) is None


@con_base
def test_la_sesion_vence_por_inactividad_y_por_tiempo(base):
    a = crear_cuenta(base, "ana@prueba.example")
    b = crear_cuenta(base, "bea@prueba.example")
    with base.begin() as c:
        assert usuarios.usuario_de_sesion(c, a.token).correo == "ana@prueba.example"
        c.execute(text("UPDATE acceso.sesiones SET ultimo_uso = now() - interval '3 hours' WHERE usuario_id = :i"),
                  {"i": a.id})
        c.execute(text("UPDATE acceso.sesiones SET vence = now() - interval '1 second' WHERE usuario_id = :i"),
                  {"i": b.id})
        assert usuarios.usuario_de_sesion(c, a.token) is None and usuarios.usuario_de_sesion(c, b.token) is None
        assert usuarios.usuario_de_sesion(c, "inventado") is None


@con_base
def test_salir_cierra_la_sesion_en_la_base(base):
    a = crear_cuenta(base, "ana@prueba.example")
    cli = TestClient(app, cookies=a.cookies)
    assert cli.get("/explorar", follow_redirects=False).status_code == 200
    cli.get("/salir")
    viejo = TestClient(app, cookies=a.cookies)                                  # aunque alguien guardó la cookie
    assert viejo.get("/explorar", follow_redirects=False).headers["location"].startswith("/ingresar")


@con_base
def test_desactivar_cierra_sesiones_y_corta_la_api(base):
    jefe = crear_cuenta(base, "admin@prueba.example", "admin")
    est = crear_cuenta(base, "est@prueba.example", "usuario", ("api",), "estudiante")
    assert TestClient(app).get("/sources", headers=est.cabeceras).status_code == 200
    r = TestClient(app, cookies=jefe.cookies).post(f"/usuarios/{est.id}", data={"accion": "desactivar"},
                                                   follow_redirects=False)
    assert r.status_code == 303
    assert TestClient(app).get("/sources", headers=est.cabeceras).status_code == 401
    assert TestClient(app, cookies=est.cookies).get("/", follow_redirects=False).status_code == 303
    _, r = entrar("est@prueba.example")
    assert "error=1" in r.headers["location"]


@con_base
def test_cambiar_la_contrasena_cierra_las_demas_sesiones(base):
    a = crear_cuenta(base, "ana@prueba.example")
    otra, _ = entrar("ana@prueba.example")
    actual = TestClient(app, cookies=a.cookies)
    r = actual.post("/cuenta/clave", data={"actual": "mala", "clave": "otra frase larga", "confirmar": "otra frase larga"})
    assert r.status_code == 400 and "no es correcta" in r.text
    r = actual.post("/cuenta/clave", data={"actual": CLAVE, "clave": "otra frase larga", "confirmar": "otra frase larga"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert actual.get("/cuenta", follow_redirects=False).status_code == 200
    assert otra.get("/cuenta", follow_redirects=False).status_code == 303
    assert entrar("ana@prueba.example", "otra frase larga")[1].headers["location"] == "/"


@con_base
def test_jerarquia_de_roles(base):
    s = crear_cuenta(base, "super@prueba.example", "superadmin")
    a = crear_cuenta(base, "admin@prueba.example", "admin")
    otro = crear_cuenta(base, "ana@prueba.example")
    jefe = TestClient(app, cookies=a.cookies)
    for datos in ({"accion": "desactivar"}, {"accion": "rol", "rol": "usuario"}, {"accion": "restablecer"}):
        assert jefe.post(f"/usuarios/{s.id}", data=datos).status_code == 403       # no toca al superadministrador
    assert jefe.post(f"/usuarios/{otro.id}", data={"accion": "rol", "rol": "superadmin"}).status_code == 403
    assert jefe.post(f"/usuarios/{a.id}", data={"accion": "desactivar"}).status_code == 403    # ni a sí mismo
    assert jefe.post(f"/usuarios/{otro.id}", data={"accion": "rol", "rol": "admin"},
                     follow_redirects=False).status_code == 303
    assert cuenta(base, "ana@prueba.example").rol == "admin"
    with base.begin() as c, pytest.raises(usuarios.NoPermitido, match="al menos un superadministrador"):
        usuarios.desactivar(c, None, s.id)                                     # la terminal tampoco deja sin ninguno
    r = CliRunner().invoke(cli_app, ["desactivar", "--correo", "super@prueba.example"])
    assert r.exit_code == 1 and "al menos un superadministrador" in r.output


@con_base
def test_el_docente_aprueba_a_su_curso_con_permiso_de_api(base):
    doc = crear_cuenta(base, "docente@prueba.example", "usuario", ("docente",), "docente")
    otro_doc = crear_cuenta(base, "docente2@prueba.example", "usuario", ("docente",), "docente")
    for i, vinculo in enumerate(("estudiante", "estudiante", "docente")):
        TestClient(app).post("/registro", data=REGISTRO | CASILLAS | {"correo": f"p{i}@prueba.example", "vinculo": vinculo})
    ids = {x.correo: x.id for x in (cuenta(base, f"p{i}@prueba.example") for i in range(3))}
    cli = TestClient(app, cookies=doc.cookies)
    pagina = cli.get("/usuarios").text
    assert "p0@prueba.example" in pagina and "p2@prueba.example" not in pagina   # solo ve estudiantes
    r = cli.post("/usuarios/aprobar", data={"ids": [ids["p0@prueba.example"], ids["p1@prueba.example"]], "api": "1",
                                            "accion": "aprobar"}, follow_redirects=False)
    assert r.status_code == 303
    p0 = cuenta(base, "p0@prueba.example")
    assert p0.estado == "activa" and p0.permisos == {"api"} and p0.aprobada_por == doc.id
    assert cli.post("/usuarios/aprobar", data={"ids": [ids["p2@prueba.example"]]}).status_code == 403   # un docente no
    assert cuenta(base, "p2@prueba.example").estado == "pendiente"
    # otro docente puede quitarle la API, pero no desactivarla: la aprobó el primero
    cli2 = TestClient(app, cookies=otro_doc.cookies)
    assert cli2.post(f"/usuarios/{p0.id}", data={"accion": "desactivar"}).status_code == 403
    assert cli2.post(f"/usuarios/{p0.id}", data={"accion": "api", "valor": "0"}, follow_redirects=False).status_code == 303
    assert cuenta(base, "p0@prueba.example").permisos == set()
    assert cli.post(f"/usuarios/{p0.id}", data={"accion": "desactivar"}, follow_redirects=False).status_code == 303
    assert cli.get("/cargar").status_code == 403                                # sigue siendo un usuario final
    # al quitarle el permiso de docente pierde la gestión
    jefe = TestClient(app, cookies=crear_cuenta(base, "admin@prueba.example", "admin").cookies)
    jefe.post(f"/usuarios/{doc.id}", data={"accion": "docente", "valor": "0"})
    assert cli.get("/usuarios").status_code == 403


@con_base
def test_claves_de_api_personales(base):
    est = crear_cuenta(base, "est@prueba.example", "usuario", (), "estudiante")
    cli = TestClient(app, cookies=est.cookies)
    assert est.api is None and "no tiene permiso para usar la API" in cli.get("/cuenta").text
    r = cli.post("/cuenta/claves-api", data={"etiqueta": "RStudio", "dias": "30"})
    assert r.status_code == 400
    with base.begin() as c:
        c.execute(text("UPDATE acceso.usuarios SET permisos = '{api}' WHERE id = :i"), {"i": est.id})
    r = cli.post("/cuenta/claves-api", data={"etiqueta": "RStudio", "dias": "30"})
    clave = r.text.split('id="clave-nueva">')[1].split("<")[0]
    assert r.status_code == 200 and clave.startswith("pd_") and r.headers["cache-control"] == "no-store"
    assert clave not in cli.get("/cuenta").text                                 # se muestra una sola vez
    assert TestClient(app).get("/sources", headers={"X-API-Key": clave}).status_code == 200
    with base.connect() as c:
        k = c.execute(text("SELECT id FROM acceso.claves_api WHERE usuario_id = :i AND nombre = 'RStudio'"),
                      {"i": est.id}).scalar_one()
    cli.post(f"/cuenta/claves-api/{k}/revocar")
    assert TestClient(app).get("/sources", headers={"X-API-Key": clave}).status_code == 401
    otra = cli.post("/cuenta/claves-api", data={"etiqueta": "Python", "dias": "30"}).text
    otra = otra.split('id="clave-nueva">')[1].split("<")[0]
    with base.begin() as c:
        c.execute(text("UPDATE acceso.claves_api SET vence = now() - interval '1 second' WHERE nombre = 'Python'"))
    assert TestClient(app).get("/sources", headers={"X-API-Key": otra}).status_code == 401
    assert TestClient(app).get("/sources/x/profile-history/y", headers={"X-API-Key": otra}).status_code == 401


@con_base
def test_el_enlace_para_una_contrasena_nueva_sirve_una_vez(base):
    jefe = crear_cuenta(base, "admin@prueba.example", "admin")
    ana = crear_cuenta(base, "ana@prueba.example")
    r = TestClient(app, cookies=jefe.cookies).post(f"/usuarios/{ana.id}", data={"accion": "restablecer"})
    enlace = r.text.split('id="enlace-unico">')[1].split("<")[0]
    ruta = enlace.split("testserver")[1]
    assert r.headers["cache-control"] == "no-store" and ruta.startswith("/restablecer/")
    anonimo = TestClient(app)
    assert "Hola, Ana" in anonimo.get(ruta).text
    r = anonimo.post(ruta, data={"clave": "frase nueva larga", "confirmar": "frase nueva larga"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/ingresar?restablecida=1"
    assert anonimo.get(ruta).status_code == 410                                 # ya se usó
    assert TestClient(app, cookies=ana.cookies).get("/", follow_redirects=False).status_code == 303   # cerró sesiones
    assert entrar("ana@prueba.example", "frase nueva larga")[1].headers["location"] == "/"
    with base.begin() as c:
        token = usuarios.crear_enlace(c, None, ana.id)
        c.execute(text("UPDATE acceso.enlaces SET vence = now() - interval '1 second' WHERE usado_en IS NULL"))
    assert TestClient(app).get(f"/restablecer/{token}").status_code == 410     # vencido


@con_base
def test_la_auditoria_registra_sin_secretos(base):
    jefe = crear_cuenta(base, "admin@prueba.example", "admin")
    entrar("admin@prueba.example", "mala")
    entrar("admin@prueba.example")
    cli = TestClient(app, cookies=jefe.cookies)
    pagina = cli.get("/usuarios/auditoria").text
    assert "ingreso_fallido" in pagina and "ingreso" in pagina and CLAVE not in pagina and "mala" not in pagina
    est = crear_cuenta(base, "est@prueba.example")
    assert TestClient(app, cookies=est.cookies).get("/usuarios/auditoria").status_code == 403


@con_base
def test_comandos_de_cuentas(base):
    ejecutar = CliRunner().invoke
    r = ejecutar(cli_app, ["crear-superadmin", "--correo", "Super@Prueba.example", "--nombre", "Super Prueba",
                           "--clave", "corta"])
    assert r.exit_code == 1 and "al menos 12" in r.output
    r = ejecutar(cli_app, ["crear-superadmin", "--correo", "Super@Prueba.example", "--nombre", "Super Prueba",
                           "--clave", "una frase larga de prueba"])
    assert r.exit_code == 0, r.output
    assert cuenta(base, "super@prueba.example").rol == "superadmin"
    r = ejecutar(cli_app, ["usuarios"])
    assert "super@prueba.example" in r.output and "Superadministrador" in r.output
    r = ejecutar(cli_app, ["restablecer", "--correo", "super@prueba.example", "--url", "https://plataforma.example/"])
    assert r.exit_code == 0 and r.output.startswith("https://plataforma.example/restablecer/")
    # sin cuenta pendiente de aceptar, el primer ingreso pide los textos legales
    cli, r = entrar("super@prueba.example", "una frase larga de prueba")
    assert cli.get("/", follow_redirects=False).headers["location"].startswith("/aceptar")


@con_base
def test_la_pagina_de_ingreso_avisa_si_no_hay_superadministrador(base):
    assert "todavía no tiene un superadministrador" in TestClient(app).get("/ingresar").text
    crear_cuenta(base, "super@prueba.example", "superadmin")
    assert "todavía no tiene un superadministrador" not in TestClient(app).get("/ingresar").text


@con_base
def test_en_modo_local_no_hay_cuentas(base, monkeypatch):
    monkeypatch.setattr(get_settings(), "acceso", "abierto_local")
    cli = TestClient(app)
    for ruta in ("/registro", "/cuenta"):
        assert cli.get(ruta, follow_redirects=False).headers["location"] == "/"
    assert cli.get("/usuarios").status_code == 200                              # el equipo local administra


def test_los_avisos_van_por_codigo():
    assert all(isinstance(v, str) for v in web_usuarios.AVISOS.values())
