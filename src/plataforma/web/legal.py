"""Páginas legales (Términos, Política de Privacidad, Política de Cookies), nueva aceptación y revocación.

Los tres textos son públicos: hay que poder leerlos antes de ingresar. Aceptar y revocar piden una sesión.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import SQLAlchemyError

from .. import cumplimiento, usuarios
from ..config import acceso_abierto
from . import consentimiento
from .consentimiento import Casillas
from .rutas import (
    RequiereIngreso,
    _acepto,
    _destino_seguro,
    abrir_conexion,
    hay_sesion,
    render,
    token_de,
    usuario_actual,
)

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)


def _pagina(request: Request, documento: str, **extra):
    return render(request, DOCS[documento], seccion=None, con_sesion=hay_sesion(request), **extra)


DOCS = {d.clave: d.plantilla for d in cumplimiento.DOCUMENTOS.values()}


@router.get("/terminos")
def terminos(request: Request):
    return _pagina(request, "terminos")


@router.get("/privacidad")
def privacidad(request: Request):
    return _pagina(request, "privacidad", puede_revocar=hay_sesion(request))


@router.get("/cookies")
def cookies(request: Request):
    return _pagina(request, "cookies")


# ------------------------------------------------------------------- nueva aceptación
def _cuenta_de_sesion(request: Request) -> usuarios.Usuario:
    u = usuario_actual(request)
    if u is None:
        raise RequiereIngreso(request.url.path)
    return u


def _pantalla_aceptar(request: Request, destino: str, status: int = 200, error: str | None = None):
    return render(request, "aceptar.html", status, siguiente=destino, error=error, seccion=None, con_sesion=True,
                  lateral=None)


@router.get("/aceptar")
def aceptar_form(request: Request, siguiente: str = "/"):
    destino = _destino_seguro(siguiente)
    if acceso_abierto():
        return RedirectResponse(destino, 303)
    if _acepto(request, _cuenta_de_sesion(request)):
        return RedirectResponse(destino, 303)
    return _pantalla_aceptar(request, destino)


@router.post("/aceptar")
def aceptar(request: Request, siguiente: str = Form("/"), casillas: Casillas = Depends()):
    destino = _destino_seguro(siguiente)
    if acceso_abierto():
        return RedirectResponse(destino, 303)
    u = _cuenta_de_sesion(request)
    if not casillas.completas:
        return _pantalla_aceptar(request, destino, 400, consentimiento.FALTAN_CASILLAS)
    try:
        with abrir_conexion(request) as conn:
            cumplimiento.registrar(conn, u.sujeto, "actualizacion")
            conn.commit()
    except SQLAlchemyError:
        log.exception("no se pudo registrar la nueva aceptación")
        return _pantalla_aceptar(request, destino, 503,
                                 "No pudimos registrar tu aceptación. Intenta de nuevo en unos minutos.")
    return RedirectResponse(destino, 303)


# ------------------------------------------------------------------------- revocación
@router.post("/privacidad/revocar")
def revocar(request: Request):
    """Retira la autorización y los términos: queda constancia, se cierra la sesión y se borran las cookies."""
    if acceso_abierto():
        return RedirectResponse("/privacidad", 303)
    u = _cuenta_de_sesion(request)
    try:
        with abrir_conexion(request) as conn:
            cumplimiento.registrar(conn, u.sujeto, "revocacion", accion="revocar")
            usuarios.cerrar_sesion(conn, token_de(request))
            conn.commit()
    except SQLAlchemyError:
        log.exception("no se pudo registrar la revocación")
        return render(request, "error.html", 503, titulo="No pudimos registrar la revocación", seccion=None,
                      con_sesion=True, mensaje="Tu sesión sigue abierta. Intenta de nuevo, o escribe al canal de "
                                               "consultas de la Política de Privacidad.")
    r = RedirectResponse("/ingresar?revocada=1", 303)
    consentimiento.borrar_cookies(r)
    return r
