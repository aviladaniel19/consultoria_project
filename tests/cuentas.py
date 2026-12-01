"""Cuentas para las pruebas: crea una cuenta activa con sesión abierta y, si puede, una clave de la API."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine, text

from plataforma import cumplimiento, usuarios
from plataforma.cumplimiento import COOKIE_SESION

CLAVE = "clave-de-prueba-larga"          # la contraseña de todas las cuentas de prueba


@dataclass
class Cuenta:
    id: int
    correo: str
    nombre: str
    token: str
    api: str | None

    @property
    def cookies(self) -> dict[str, str]:
        return {COOKIE_SESION: self.token}

    @property
    def cabeceras(self) -> dict[str, str]:
        return {"X-API-Key": self.api} if self.api else {}


def crear_cuenta(engine: Engine, correo: str, rol: str = "usuario", permisos: tuple[str, ...] = (),
                 vinculo: str = "otro", nombre: str | None = None, aceptar: bool = True,
                 aprobada_por: int | None = None) -> Cuenta:
    """Cuenta activa con una sesión abierta. `aceptar` registra que aceptó los textos legales vigentes."""
    nombre = nombre or correo.split("@")[0].replace(".", " ").title()
    with engine.begin() as c:
        uid = usuarios.crear(c, correo, nombre, CLAVE, rol=rol, vinculo=vinculo)
        if permisos or aprobada_por:
            c.execute(text("UPDATE acceso.usuarios SET permisos = :p, aprobada_por = :a WHERE id = :i"),
                      {"p": list(permisos), "a": aprobada_por, "i": uid})
        u = usuarios.obtener(c, uid)
        token = usuarios.abrir_sesion(c, uid)
        api = usuarios.crear_clave_api(c, u, "pruebas") if u.usa_api else None
        if aceptar:
            cumplimiento.registrar(c, u.sujeto, "pruebas")
    return Cuenta(uid, u.correo, nombre, token, api)
