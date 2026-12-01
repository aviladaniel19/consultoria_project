"""Aceptación explícita en la web: las dos casillas, su registro y la cookie de sesión.

Las dos casillas son independientes: una acepta los Términos y la otra autoriza el tratamiento de datos personales
(Ley 1581 de 2012, art. 9). El servidor las exige aunque el navegador no lo haga. Este es el único módulo que fija
cookies (`plataforma cumplimiento` lo verifica), así el inventario de la Política de Cookies siempre es completo.
"""
from __future__ import annotations

from fastapi import Form, Request
from fastapi.responses import Response
from sqlalchemy import Connection

from .. import cumplimiento
from ..config import acceso_abierto, get_settings
from ..cumplimiento import COOKIE_SESION, COOKIES_RETIRADAS

FALTAN_CASILLAS = ("Para continuar marca las dos casillas: aceptar los Términos y Condiciones y autorizar el "
                   "tratamiento de tus datos personales. Son independientes y puedes leer cada texto antes.")


class Casillas:
    """Dependencia de FastAPI: las dos casillas de un formulario. `Depends()` la llena desde el cuerpo del formulario."""

    def __init__(self, acepto_terminos: str = Form(""), acepto_datos: str = Form("")):
        self.terminos = bool(acepto_terminos)
        self.datos = bool(acepto_datos)

    @property
    def completas(self) -> bool:
        return self.terminos and self.datos


def sujeto_de(request: Request) -> str:
    """Quién acepta: el número de la cuenta de la sesión («u12»), o «local» cuando no hay ingreso."""
    if acceso_abierto():
        return "local"
    from .rutas import usuario_actual  # rutas importa este módulo

    u = usuario_actual(request)
    return u.sujeto if u else "local"


def registrar(conn: Connection, request: Request, contexto: str) -> None:
    """Deja constancia de la aceptación en la misma transacción del dato que se guarda."""
    cumplimiento.registrar(conn, sujeto_de(request), contexto)


def fijar_sesion(response: Response, request: Request, token: str) -> None:
    """Abre la sesión: el código aleatorio que la identifica. La base guarda solo su huella."""
    response.set_cookie(COOKIE_SESION, token, httponly=True, samesite="strict", secure=request.url.scheme == "https",
                        max_age=60 * 60 * get_settings().sesion_horas)


def borrar_cookies(response: Response) -> None:
    for nombre in (COOKIE_SESION, *COOKIES_RETIRADAS):
        response.delete_cookie(nombre)
