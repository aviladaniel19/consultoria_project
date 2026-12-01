"""Cuentas en la web: solicitar una cuenta, poner una contraseña nueva con un enlace, «Mi cuenta» y la gestión de cuentas.

Las reglas de quién puede qué viven en `plataforma.usuarios.puede`; aquí solo se arman las pantallas. No hay servidor de
correo: los enlaces para restablecer la contraseña se muestran a quien los crea para que se los entregue a la persona.
"""
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from .. import cumplimiento, usuarios
from ..config import acceso_abierto, get_settings, split_csv
from ..seguridad import intentos_registro
from ..usuarios import ErrorCuenta, Usuario
from . import consentimiento
from .consentimiento import Casillas
from .rutas import (
    SinPermiso,
    abrir_conexion,
    conexion,
    gestion_cuentas,
    ip_de,
    render,
    sesion,
    token_de,
    usuario_actual,
)

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)

AVISOS = {   # mensajes después de una acción; van por código para que un enlace no pueda inyectar texto
    "aprobar": "Cuenta aprobada.", "aprobar_varias": "Cuentas aprobadas.", "rechazar": "Solicitud rechazada.",
    "rechazar_varias": "Solicitudes rechazadas.", "desactivar": "Cuenta desactivada y sesiones cerradas.",
    "reactivar": "Cuenta reactivada.", "rol": "Rol cambiado. La persona debe volver a ingresar.",
    "docente": "Permiso de docente actualizado.", "api": "Permiso de API actualizado.",
    "cerrar_sesiones": "Se cerraron las sesiones de la cuenta.", "ninguna": "No seleccionaste ninguna solicitud.",
    "clave": "Contraseña cambiada. Cerramos tus demás sesiones.", "sesiones": "Cerramos tus demás sesiones.",
    "revocada": "Clave revocada: deja de servir de inmediato.",
}


def _a_inicio_si_local():
    return RedirectResponse("/", 303) if acceso_abierto() else None


# ------------------------------------------------------------------------ solicitar una cuenta
def _pagina_registro(request: Request, status: int = 200, **ctx: Any):
    dominios = [d.lstrip("@") for d in split_csv(get_settings().dominios_registro)]
    return render(request, "registro.html", status, seccion=None, con_sesion=False, lateral=None,
                  vinculos=usuarios.VINCULOS, dominios=dominios, clave_min=usuarios.CLAVE_MIN, **ctx)


@router.get("/registro")
def registro_form(request: Request):
    return _a_inicio_si_local() or _pagina_registro(request, valores={})


@router.post("/registro")
def registro(request: Request, nombre: str = Form(""), correo: str = Form(""), vinculo: str = Form(""),
             curso: str = Form(""), clave: str = Form(""), confirmar: str = Form(""), casillas: Casillas = Depends()):
    if local := _a_inicio_si_local():
        return local
    ip = ip_de(request)
    valores = {"nombre": nombre, "correo": correo, "vinculo": vinculo, "curso": curso}   # nunca la contraseña
    if espera := intentos_registro.bloqueado(ip):
        return render(request, "error.html", 429, titulo="Demasiadas solicitudes", seccion=None, con_sesion=False,
                      mensaje=f"Se enviaron varias solicitudes desde tu conexión. Intenta de nuevo en "
                              f"{-(-espera // 60)} minutos.", headers={"Retry-After": str(espera)})
    intentos_registro.fallo(ip)              # cuenta toda solicitud: es un límite de volumen, no de errores
    error = usuarios.validar_registro(correo, nombre, vinculo, clave, confirmar, curso)
    if error is None and not casillas.completas:
        error = consentimiento.FALTAN_CASILLAS
    if error:
        return _pagina_registro(request, 400, error=error, valores=valores)
    try:
        with abrir_conexion(request) as conn:
            nuevo = usuarios.registrar(conn, correo, nombre, vinculo, clave, curso, ip)
            if nuevo is not None:            # la autorización queda en la misma transacción que la cuenta
                cumplimiento.registrar(conn, f"u{nuevo}", "registro")
            conn.commit()
    except SQLAlchemyError:
        log.exception("no se pudo guardar la solicitud de cuenta")
        return _pagina_registro(request, 503, valores=valores,
                                error="No pudimos guardar tu solicitud. Intenta de nuevo en unos minutos.")
    # Mismo mensaje si el correo ya existía: la página no revela quién tiene cuenta.
    return _pagina_registro(request, enviada=True, valores={})


# ------------------------------------------------------------------------ restablecer la contraseña
@router.get("/restablecer/{token}")
def restablecer_form(request: Request, token: str):
    if local := _a_inicio_si_local():
        return local
    with abrir_conexion(request) as conn:
        u = usuarios.usuario_de_enlace(conn, token)
    return render(request, "restablecer.html", 200 if u else 410, seccion=None, con_sesion=False, lateral=None,
                  token=token, valido=u is not None, nombre=u.nombre if u else None, clave_min=usuarios.CLAVE_MIN)


@router.post("/restablecer/{token}")
def restablecer(request: Request, token: str, clave: str = Form(""), confirmar: str = Form("")):
    if local := _a_inicio_si_local():
        return local
    try:
        with abrir_conexion(request) as conn:
            usuarios.usar_enlace(conn, token, clave, confirmar, ip_de(request))
            conn.commit()
    except ErrorCuenta as e:
        with abrir_conexion(request) as conn:
            u = usuarios.usuario_de_enlace(conn, token)
        return render(request, "restablecer.html", 400 if u else 410, seccion=None, con_sesion=False, lateral=None,
                      token=token, valido=u is not None, nombre=u.nombre if u else None, error=str(e),
                      clave_min=usuarios.CLAVE_MIN)
    r = RedirectResponse("/ingresar?restablecida=1", 303)
    consentimiento.borrar_cookies(r)
    return r


# ------------------------------------------------------------------------ mi cuenta
def _cuenta(request: Request) -> Usuario:
    u = usuario_actual(request)
    if u is None:
        raise SinPermiso("Necesitas una sesión.")
    return u


def _pagina_cuenta(request: Request, conn: Connection, status: int = 200, **ctx: Any):
    u = _cuenta(request)
    return render(request, "cuenta.html", status, seccion="cuenta", con_sesion=True, u=u,
                  sesiones=usuarios.sesiones_de(conn, u.id, token_de(request)),
                  claves=usuarios.claves_api_de(conn, u.id), dias_api=usuarios.CLAVE_API_DIAS,
                  dias_api_max=usuarios.CLAVE_API_DIAS_MAX, clave_min=usuarios.CLAVE_MIN,
                  vinculos=usuarios.VINCULOS, aviso=AVISOS.get(request.query_params.get("ok", "")), **ctx)


@router.get("/cuenta")
def cuenta(request: Request, _s: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    return _a_inicio_si_local() or _pagina_cuenta(request, conn)


@router.post("/cuenta/clave")
def cuenta_clave(request: Request, actual: str = Form(""), clave: str = Form(""), confirmar: str = Form(""),
                 _s: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    if local := _a_inicio_si_local():
        return local
    try:
        usuarios.cambiar_clave(conn, _cuenta(request), actual, clave, confirmar, token_de(request), ip_de(request))
        conn.commit()
    except ErrorCuenta as e:
        conn.rollback()
        return _pagina_cuenta(request, conn, 400, error_clave=str(e))
    return RedirectResponse("/cuenta?ok=clave", 303)


@router.post("/cuenta/claves-api")
def cuenta_crear_clave(request: Request, etiqueta: str = Form(""), dias: int = Form(usuarios.CLAVE_API_DIAS),
                       _s: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    if local := _a_inicio_si_local():
        return local
    try:
        nueva = usuarios.crear_clave_api(conn, _cuenta(request), etiqueta, dias, ip_de(request))
        conn.commit()
    except ErrorCuenta as e:
        conn.rollback()
        return _pagina_cuenta(request, conn, 400, error_api=str(e))
    # La clave completa se muestra solo en esta respuesta; no va en la URL ni queda guardada.
    return _pagina_cuenta(request, conn, nueva_clave=nueva, headers={"Cache-Control": "no-store"})


@router.post("/cuenta/claves-api/{clave_id}/revocar")
def cuenta_revocar_clave(request: Request, clave_id: int, _s: bool = Depends(sesion),
                         conn: Connection = Depends(conexion)):
    if local := _a_inicio_si_local():
        return local
    usuarios.revocar_clave_api(conn, _cuenta(request), clave_id, ip_de(request))
    conn.commit()
    return RedirectResponse("/cuenta?ok=revocada", 303)


@router.post("/cuenta/sesiones/cerrar")
def cuenta_cerrar_sesiones(request: Request, _s: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    if local := _a_inicio_si_local():
        return local
    u = _cuenta(request)
    usuarios.cerrar_sesiones(conn, u.id, excepto=token_de(request))
    usuarios.auditar(conn, u, "cerrar_sesiones", u.id, "las demás", ip_de(request))
    conn.commit()
    return RedirectResponse("/cuenta?ok=sesiones", 303)


# ------------------------------------------------------------------------ gestión de cuentas
ESTADOS_PESTANA = ("pendiente", "activa", "desactivada")


def _nombres_por_id(conn: Connection, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    filas = conn.execute(text("SELECT id, nombre FROM acceso.usuarios WHERE id = ANY(:i)"), {"i": sorted(ids)})
    return {f.id: f.nombre for f in filas}


def _pagina_usuarios(request: Request, conn: Connection, actor: Usuario, estado: str, curso: str | None,
                     status: int = 200, **ctx: Any):
    estado = estado if estado in ESTADOS_PESTANA else "pendiente"
    lista = usuarios.listar(conn, actor, estado, curso)
    return render(request, "usuarios.html", status, seccion="usuarios", con_sesion=not acceso_abierto(),
                  actor=actor, estado=estado, curso=curso or "", lista=lista, conteos=usuarios.conteos(conn, actor),
                  cursos=usuarios.cursos(conn), acciones={u.id: usuarios.acciones_posibles(actor, u) for u in lista},
                  aprobadores=_nombres_por_id(conn, {u.aprobada_por for u in lista if u.aprobada_por}),
                  ESTADOS=usuarios.ESTADOS, VINCULOS=usuarios.VINCULOS, NOMBRE_ROL=usuarios.NOMBRE_ROL,
                  ROLES=usuarios.ROLES, aviso=AVISOS.get(request.query_params.get("ok", "")), **ctx)


def _volver(estado: str, curso: str, ok: str) -> RedirectResponse:
    q = {"estado": estado, "ok": ok} | ({"curso": curso} if curso else {})
    return RedirectResponse(f"/usuarios?{urlencode(q)}", 303)


@router.get("/usuarios")
def usuarios_lista(request: Request, estado: str = "pendiente", curso: str | None = None,
                   actor: Usuario = Depends(gestion_cuentas), conn: Connection = Depends(conexion)):
    return _pagina_usuarios(request, conn, actor, estado, curso)


@router.post("/usuarios/aprobar")
def usuarios_aprobar_varias(request: Request, ids: list[int] = Form([]), accion: str = Form("aprobar"),
                            api: str = Form(""), estado: str = Form("pendiente"), curso: str = Form(""),
                            actor: Usuario = Depends(gestion_cuentas), conn: Connection = Depends(conexion)):
    """Aprobar o rechazar varias solicitudes a la vez, por ejemplo un docente con su curso."""
    if not ids:
        return _volver(estado, curso, "ninguna")
    if accion not in ("aprobar", "rechazar"):
        raise HTTPException(400)
    ip = ip_de(request)
    try:
        for i in ids:
            if accion == "aprobar":
                usuarios.aprobar(conn, actor, i, "usuario", api=bool(api), ip=ip)
            else:
                usuarios.rechazar(conn, actor, i, ip=ip)
        conn.commit()
    except ErrorCuenta as e:
        conn.rollback()                      # todo o nada: si una no se puede, no se aplica ninguna
        return _pagina_usuarios(request, conn, actor, estado, curso, 403, error=str(e))
    return _volver(estado, curso, f"{accion}_varias")


@router.post("/usuarios/{usuario_id}")
def usuarios_accion(request: Request, usuario_id: int, accion: str = Form(...), rol: str = Form("usuario"),
                    valor: str = Form(""), estado: str = Form("pendiente"), curso: str = Form(""),
                    actor: Usuario = Depends(gestion_cuentas), conn: Connection = Depends(conexion)):
    ip = ip_de(request)
    enlace = None
    try:
        if accion in ("aprobar", "aprobar_admin"):
            usuarios.aprobar(conn, actor, usuario_id, "admin" if accion == "aprobar_admin" else "usuario", ip=ip)
            accion = "aprobar"
        elif accion == "rechazar":
            usuarios.rechazar(conn, actor, usuario_id, ip)
        elif accion == "desactivar":
            usuarios.desactivar(conn, actor, usuario_id, ip)
        elif accion == "reactivar":
            usuarios.reactivar(conn, actor, usuario_id, ip)
        elif accion == "rol":
            usuarios.cambiar_rol(conn, actor, usuario_id, rol, ip)
        elif accion in ("docente", "api"):
            usuarios.fijar_permiso(conn, actor, usuario_id, accion, valor == "1", ip)
        elif accion == "cerrar_sesiones":
            objetivo = usuarios.obtener(conn, usuario_id)
            if objetivo is None or not usuarios.puede(actor, "cerrar_sesiones", objetivo):
                raise usuarios.NoPermitido("No tienes permiso para hacer eso con esta cuenta.")
            usuarios.cerrar_sesiones(conn, usuario_id)
            usuarios.auditar(conn, actor, "cerrar_sesiones", usuario_id, ip=ip)
        elif accion == "restablecer":
            enlace = usuarios.crear_enlace(conn, actor, usuario_id, ip)
        else:
            raise HTTPException(400)
        conn.commit()
    except ErrorCuenta as e:
        conn.rollback()
        return _pagina_usuarios(request, conn, actor, estado, curso, 403, error=str(e))
    if enlace:
        objetivo = usuarios.obtener(conn, usuario_id)
        url = f"{str(request.base_url).rstrip('/')}/restablecer/{enlace}"
        # El enlace se muestra una sola vez y no queda en el historial: quien lo pidió se lo entrega a la persona.
        return _pagina_usuarios(request, conn, actor, estado, curso, enlace=url, enlace_para=objetivo,
                                horas_enlace=usuarios.ENLACE_HORAS, headers={"Cache-Control": "no-store"})
    return _volver(estado, curso, accion)


@router.get("/usuarios/auditoria")
def usuarios_auditoria(request: Request, actor: Usuario = Depends(gestion_cuentas),
                       conn: Connection = Depends(conexion)):
    if not usuarios.puede(actor, "auditoria"):
        raise SinPermiso("La auditoría de cuentas es para administración.")
    return render(request, "usuarios_auditoria.html", seccion="usuarios", con_sesion=not acceso_abierto(),
                  eventos=usuarios.auditoria(conn))
