from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from plataforma import usuarios
from plataforma.api import main
from plataforma.api.main import es_administracion, require_key
from plataforma.config import get_settings, split_csv
from plataforma.seguridad import intentos_clave
from plataforma.usuarios import Usuario

PETICION = SimpleNamespace(client=SimpleNamespace(host="10.0.0.9"))
ESTUDIANTE = Usuario(id=5, correo="e@x.co", nombre="E", rol="usuario", vinculo="estudiante", estado="activa",
                     permisos=frozenset({"api"}))
ADMIN = Usuario(id=6, correo="a@x.co", nombre="A", rol="admin", vinculo="docente", estado="activa")
CLAVE_E, CLAVE_A = "pd_1234abcd_" + "e" * 30, "pd_9999eeee_" + "a" * 30


@pytest.fixture
def cuentas(monkeypatch):
    """La API en modo cuentas, con la búsqueda de claves simulada: aquí se prueba la regla, no la base."""
    monkeypatch.setattr(get_settings(), "acceso", "usuarios")
    claves = {CLAVE_E: ESTUDIANTE, CLAVE_A: ADMIN}
    monkeypatch.setattr(main, "_buscar_clave", lambda k: claves.get(k))
    intentos_clave.reiniciar()
    yield
    intentos_clave.reiniciar()


def test_split_csv():
    assert split_csv(" a, ,b ,") == ["a", "b"] and split_csv("") == []


def test_en_modo_local_la_api_no_pide_clave():
    assert require_key(PETICION, None) is usuarios.LOCAL


def test_el_modo_de_claves_compartidas_se_lee_como_cuentas(monkeypatch):
    from plataforma.config import Settings

    monkeypatch.setenv("PLATAFORMA_ACCESO", "claves")
    assert Settings().acceso == "usuarios"


def test_la_clave_identifica_a_su_duena(cuentas):
    assert require_key(PETICION, CLAVE_E) is ESTUDIANTE and require_key(PETICION, CLAVE_A) is ADMIN


def test_los_permisos_salen_del_rol_de_la_cuenta(cuentas):
    assert es_administracion(ESTUDIANTE) is False and es_administracion(ADMIN) is True


@pytest.mark.parametrize("clave", [None, "", "otra", CLAVE_E + " ", "clave-docentes"])
def test_rechaza_clave_ausente_o_invalida(cuentas, clave):
    with pytest.raises(HTTPException) as e:
        require_key(PETICION, clave)
    assert e.value.status_code == 401


def test_las_claves_compartidas_ya_no_entran(cuentas, monkeypatch):
    monkeypatch.setattr(get_settings(), "api_keys", "clave-docentes")
    with pytest.raises(HTTPException) as e:
        require_key(PETICION, "clave-docentes")
    assert e.value.status_code == 401


def test_bloquea_tras_varias_claves_incorrectas(cuentas):
    for _ in range(10):
        with pytest.raises(HTTPException):
            require_key(PETICION, "adivinando")
    with pytest.raises(HTTPException) as e:
        require_key(PETICION, CLAVE_E)       # ni la correcta, mientras dure el bloqueo
    assert e.value.status_code == 429 and int(e.value.headers["Retry-After"]) > 0


@pytest.mark.parametrize("sql", ["DELETE FROM analitico.demo", "SELECT 1; DROP TABLE x", "drop table x",
                                 "update t set a = 1"])
def test_mcp_rechaza_consultas_que_no_son_select(sql):
    pytest.importorskip("mcp")
    from plataforma.mcp_server import _consulta

    with pytest.raises(ValueError):
        _consulta(None, sql)          # se rechaza antes de tocar la base de datos
