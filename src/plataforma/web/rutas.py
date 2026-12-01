"""Frontend web: catálogo, ficha de cada dataset, explorador con filtros y salud de las fuentes.

Plantillas Jinja + HTMX servidas por la misma app FastAPI: un solo proceso, sin paso de
compilación. Las peticiones de HTMX (cabecera HX-Request) reciben solo el fragmento que cambia.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from .. import almacen, consultas, cumplimiento, usuarios
from ..config import acceso_abierto
from ..quality.mintic import servicio as calidad_mintic
from ..registry.models import CLASIFICACIONES, NATURALEZAS, TRATAMIENTOS
from ..seguridad import intentos_clave
from ..storage.catalog import CATEGORIAS_BITACORA
from ..storage.db import get_engine
from . import consentimiento, datos

log = logging.getLogger(__name__)
AQUI = Path(__file__).parent
COOKIE = cumplimiento.COOKIE_SESION
COLOMBIA = timezone(timedelta(hours=-5), "COT")   # Colombia no tiene horario de verano
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
TAMANOS_PAGINA = (25, 50, 100, 250)
ESTADOS = {   # estado de una carga -> (clase css, ícono, etiqueta)
    "success": ("ok", "✓", "Carga exitosa"),
    "success_with_warnings": ("aviso", "▲", "Con advertencias"),
    "failed_quality": ("cuarentena", "■", "En cuarentena"),
    "failed": ("error", "✕", "Falló"),
    "running": ("neutro", "…", "En curso"),
    None: ("neutro", "○", "Sin cargas"),
}
TIPOS_CARGA = {"carga": "La fuente", "agregado": "Registros agregados", "complemento": "Columnas agregadas"}
REGLAS = {"not_null": "sin vacíos", "unique": "valores únicos", "non_negative": "no negativo",
          "range": "dentro de rango", "in_set": "valores permitidos", "regex": "formato"}

templates = Jinja2Templates(directory=AQUI / "templates")
router = APIRouter(include_in_schema=False)


# ------------------------------------------------------------------------ formatos
def fmt_num(v: Any, decimales: int = 0) -> str:
    """Formato de Colombia: punto de miles y coma decimal."""
    if v is None:
        return "—"
    texto = f"{float(v):,.{decimales}f}"
    return texto.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def fmt_compacto(v: Any) -> str:
    """1.250.000.000 -> '1.250 M' (millones), útil para precios en pesos."""
    if v is None:
        return "—"
    v = float(v)
    for umbral, sufijo in ((1e12, " billones"), (1e6, " M"), (1e3, " mil")):
        if abs(v) >= umbral:
            return fmt_num(v / umbral, 1 if abs(v) < 100 * umbral else 0) + sufijo
    return fmt_num(v, 2 if v % 1 else 0)


def _local(v: datetime) -> datetime:
    return (v if v.tzinfo else v.replace(tzinfo=UTC)).astimezone(COLOMBIA)


def fmt_fecha(v: Any, hora: bool = True) -> str:
    if v is None:
        return "—"
    if isinstance(v, datetime):
        v = _local(v)
        base = f"{v.day:02d} {MESES[v.month - 1]} {v.year}"
        return f"{base}, {v:%H:%M}" if hora else base
    return f"{v.day:02d} {MESES[v.month - 1]} {v.year}"


def fmt_hace(v: datetime | None) -> str:
    if v is None:
        return "nunca"
    s = (datetime.now(UTC) - _local(v)).total_seconds()
    if s < 90:
        return "hace un momento"
    for unidad, segundos, plural in (("día", 86400, "días"), ("hora", 3600, "horas"), ("minuto", 60, "minutos")):
        if s >= segundos:
            n = int(s // segundos)
            return f"hace {n} {unidad if n == 1 else plural}"
    return "hace un momento"


def fmt_pct(v: Any, decimales: int = 1) -> str:
    return "—" if v is None else fmt_num(float(v) * 100, decimales) + " %"


def _decimales(v: Any) -> int:
    """Los decimales que el valor realmente tiene (5.1 -> 1), hasta 4; 2 en cifras de miles en adelante."""
    v = float(v)
    if v.is_integer():
        return 0
    texto = f"{abs(v):.{2 if abs(v) >= 1000 else 4}f}".rstrip("0")
    return len(texto.split(".")[1])


def fmt_celda(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return fmt_fecha(v)
    if (isinstance(v, (int, float)) and not isinstance(v, bool)) or type(v).__name__ == "Decimal":
        return fmt_num(v, _decimales(v))
    if hasattr(v, "isoformat"):
        return fmt_fecha(v, hora=False)
    return str(v)


templates.env.filters.update(num=fmt_num, compacto=fmt_compacto, fecha=fmt_fecha, hace=fmt_hace,
                             pct=fmt_pct, celda=fmt_celda)
templates.env.globals.update(ESTADOS=ESTADOS, REGLAS=REGLAS, OPERADORES=consultas.OPERADORES,
                             NUMERICOS=datos.NUMERICOS, CATEGORIAS_BITACORA=CATEGORIAS_BITACORA,
                             TIPOS_CARGA=TIPOS_CARGA, CLASIFICACIONES=CLASIFICACIONES, NATURALEZAS=NATURALEZAS,
                             TRATAMIENTOS=TRATAMIENTOS, legal=cumplimiento.contexto,
                             hay_emulador=lambda: bool(almacen.endpoint_emulador()))


# -------------------------------------------------------------------------- acceso
class RequiereIngreso(Exception):
    def __init__(self, destino: str):
        self.destino = destino


class RequiereAceptacion(Exception):
    """Hay sesión, pero la cuenta no aceptó las versiones vigentes de los textos legales."""

    def __init__(self, destino: str):
        self.destino = destino


class SinPermiso(Exception):
    """Hay sesión, pero el rol de la cuenta no alcanza para lo que pidió."""

    def __init__(self, mensaje: str = "Esta acción es para administración. Si la necesitas, pídele a un administrador "
                                      "que cambie el rol de tu cuenta."):
        self.mensaje = mensaje


def ip_de(request: Request) -> str:
    return request.client.host if request.client else "desconocida"


def token_de(request: Request) -> str | None:
    return request.cookies.get(COOKIE)


def usuario_actual(request: Request) -> usuarios.Usuario | None:
    """La cuenta de la sesión, leída una vez por petición. En modo abierto_local, la cuenta «local» con todos los
    permisos. None si no hay sesión vigente o la base no responde."""
    if acceso_abierto():
        return usuarios.LOCAL
    if hasattr(request.state, "usuario"):
        return request.state.usuario
    u = None
    if token := token_de(request):
        try:
            with abrir_conexion(request) as conn:
                u = usuarios.usuario_de_sesion(conn, token)
                conn.commit()
        except SQLAlchemyError:
            log.exception("no se pudo leer la sesión")
    request.state.usuario = u
    if u is not None:
        almacen.uso_actual().cuenta = u.id         # el recibo de AWS anota quién originó cada solicitud a S3
    return u


def _acepto(request: Request, u: usuarios.Usuario) -> bool:
    """La cuenta aceptó las versiones vigentes de los Términos y de la Política de Privacidad."""
    if acceso_abierto():
        return True
    if hasattr(request.state, "acepto"):
        return request.state.acepto
    try:
        with abrir_conexion(request) as conn:
            ok = cumplimiento.acepto_en_base(conn, u.sujeto)
    except SQLAlchemyError:
        log.exception("no se pudo leer la aceptación de los textos legales")
        ok = False
    request.state.acepto = ok
    return ok


def hay_sesion(request: Request) -> bool:
    """Hay una sesión que se pueda cerrar (no en modo abierto_local)."""
    return not acceso_abierto() and usuario_actual(request) is not None


def puede_administrar(request: Request) -> bool:
    """Cargar, actualizar y eliminar fuentes, ver perfiles. Administradores y superadministradores."""
    u = usuario_actual(request)
    return bool(u and u.es_admin)


def sesion(request: Request) -> bool:
    """Exige una sesión con los textos legales vigentes aceptados, salvo en modo abierto_local. Devuelve True cuando hay
    sesión que se pueda cerrar."""
    if acceso_abierto():
        return False
    destino = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    u = usuario_actual(request)
    if u is None:
        raise RequiereIngreso(destino)
    if not _acepto(request, u):
        raise RequiereAceptacion(destino)
    return True


def admin(request: Request, _sesion: bool = Depends(sesion)) -> None:
    if not puede_administrar(request):
        raise SinPermiso


def gestion_cuentas(request: Request, _sesion: bool = Depends(sesion)) -> usuarios.Usuario:
    """Administración de cuentas: administradores y usuarios con el permiso de docente."""
    u = usuario_actual(request)
    if not usuarios.puede(u, "ver_usuarios"):
        raise SinPermiso("Gestionar cuentas es para administración y para docentes con ese permiso.")
    return u


def _destino_seguro(destino: str | None) -> str:
    # solo rutas locales: evita que el enlace de ingreso redirija a otro sitio
    return destino if destino and destino.startswith("/") and not destino.startswith("//") else "/"


def conexion():
    with get_engine().connect() as conn:
        yield conn


@contextmanager
def abrir_conexion(request: Request):
    """Una conexión como la que reciben las rutas, también cuando la aplicación la reemplaza (pruebas). Para las rutas
    que solo la necesitan en un punto, como el ingreso, que no debe fallar si la base no responde antes de ese punto."""
    with contextmanager(request.app.dependency_overrides.get(conexion, conexion))() as conn:
        yield conn


def _lateral(request: Request) -> dict[str, Any] | None:
    """Lo que muestra el marco de cada página: datasets recientes y el resumen de la franja de estado.
    Si la base no responde devuelve None y la página (por ejemplo la de error) se muestra sin ello."""
    try:
        with abrir_conexion(request) as conn:
            items = datos.catalogo(conn)
    except Exception:  # noqa: BLE001 - el marco nunca debe tumbar la página
        return None
    fechados = sorted((d for d in items if d["construida_en"]), key=lambda d: d["construida_en"], reverse=True)
    return {
        "recientes": (fechados + [d for d in items if not d["construida_en"]])[:5],
        "datasets": len(items),
        "filas": sum(d["filas"] for d in items),
        "ultima": fechados[0]["construida_en"] if fechados else None,
    }


def _pendientes(request: Request, u: usuarios.Usuario | None) -> int | None:
    """Solicitudes de cuenta que esperan a esta persona (para la insignia del menú). None si no gestiona cuentas."""
    if not usuarios.puede(u, "ver_usuarios"):
        return None
    try:
        with abrir_conexion(request) as conn:
            return usuarios.conteos(conn, u).get("pendiente", 0)
    except SQLAlchemyError:
        return None


def render(request: Request, plantilla: str, status_code: int = 200, headers: dict[str, str] | None = None,
           **contexto: Any) -> HTMLResponse:
    contexto.setdefault("admin", puede_administrar(request))
    u = usuario_actual(request)
    # Los fragmentos (plantillas «_…») no llevan el marco de la página y solo se sirven con sesión. Sin sesión válida
    # no se muestra nada del catálogo: la página de ingreso no debe revelar qué datasets hay, ni a quien no aceptó.
    if plantilla.startswith("_"):
        contexto.setdefault("usuario", u)
    else:
        visible = acceso_abierto() or (u is not None and _acepto(request, u))
        if "lateral" not in contexto:
            contexto["lateral"] = _lateral(request) if visible else None
        contexto.setdefault("usuario", u if visible else None)
        contexto.setdefault("pendientes", _pendientes(request, u) if visible else None)
    return templates.TemplateResponse(request, plantilla, contexto, status_code=status_code, headers=headers)


def es_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def no_encontrado(request: Request, mensaje: str, con_sesion: bool) -> HTMLResponse:
    return render(request, "error.html", 404, titulo="No encontramos lo que buscas", mensaje=mensaje,
                  seccion=None, con_sesion=con_sesion)


def _sin_superadmin(request: Request) -> bool:
    try:
        with abrir_conexion(request) as conn:
            return not usuarios.hay_superadmin(conn)
    except SQLAlchemyError:
        return False


def _pagina_ingreso(request: Request, destino: str, status: int = 200, **extra: Any):
    return render(request, "ingresar.html", status, siguiente=destino, error=extra.pop("error", False),
                  sin_configurar=_sin_superadmin(request), revocada=extra.pop("revocada", False),
                  restablecida=extra.pop("restablecida", False), seccion=None, con_sesion=False)


@router.get("/ingresar")
def ingresar_form(request: Request, siguiente: str = "/", error: bool = False, revocada: bool = False,
                  restablecida: bool = False):
    if acceso_abierto():
        return RedirectResponse(_destino_seguro(siguiente), 303)
    return _pagina_ingreso(request, _destino_seguro(siguiente), error=error, revocada=revocada,
                           restablecida=restablecida)


@router.post("/ingresar")
def ingresar(request: Request, correo: str = Form(""), clave: str = Form(""), siguiente: str = Form("/")):
    destino = _destino_seguro(siguiente)
    if acceso_abierto():
        return RedirectResponse(destino, 303)
    ip = ip_de(request)
    if espera := intentos_clave.bloqueado(ip):
        return render(request, "error.html", 429, titulo="Demasiados intentos", seccion=None, con_sesion=False,
                      mensaje=f"Hubo demasiados intentos fallidos desde tu conexión. Intenta de nuevo en "
                              f"{-(-espera // 60)} minutos.", headers={"Retry-After": str(espera)})
    try:
        with abrir_conexion(request) as conn:
            u = usuarios.autenticar(conn, correo[:254], clave[:usuarios.CLAVE_MAX + 1], ip)
            token = usuarios.abrir_sesion(conn, u.id, ip) if u else None
            conn.commit()
    except SQLAlchemyError:
        log.exception("no se pudo verificar el ingreso")
        return render(request, "error.html", 503, titulo="No pudimos verificar tu ingreso", seccion=None,
                      con_sesion=False, mensaje="La base de datos no responde. Intenta de nuevo en unos minutos; si "
                                                "sigue pasando, avisa a quien administra la plataforma.")
    if u is None or token is None:
        intentos_clave.fallo(ip)
        return RedirectResponse(f"/ingresar?{urlencode({'siguiente': destino, 'error': 1})}", 303)
    intentos_clave.exito(ip)
    r = RedirectResponse(destino, 303)       # si falta aceptar los textos vigentes, `sesion` lo lleva a /aceptar
    consentimiento.fijar_sesion(r, request, token)
    return r


@router.get("/salir")
def salir(request: Request):
    if (token := token_de(request)) and not acceso_abierto():
        try:
            with abrir_conexion(request) as conn:
                usuarios.cerrar_sesion(conn, token)
                conn.commit()
        except SQLAlchemyError:
            log.exception("no se pudo cerrar la sesión en la base")
    r = RedirectResponse("/ingresar", 303)
    consentimiento.borrar_cookies(r)
    return r


# ------------------------------------------------------------------------ catálogo
@router.get("/")
def catalogo(request: Request, q: str | None = None, etiqueta: str | None = None,
             con_sesion: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    items = datos.catalogo(conn, q, etiqueta)
    ctx = {"items": items, "q": q or "", "etiqueta": etiqueta}
    if es_htmx(request):
        return render(request, "_tarjetas.html", **ctx)
    return render(request, "catalogo.html", seccion="catalogo", con_sesion=con_sesion,
                  etiquetas=datos.etiquetas(conn), **ctx)


@router.get("/buscar")
def buscar(request: Request, q: str = "", con_sesion: bool = Depends(sesion),
           conn: Connection = Depends(conexion)):
    return render(request, "_buscar.html", q=q, resultados=datos.buscar(conn, q))


# --------------------------------------------------------------------------- ficha
PESTANAS = {"vista": "Vista previa", "columnas": "Columnas", "calidad": "Calidad",
            "indicadores": "Indicadores", "gobernanza": "Gobernanza", "bitacora": "Bitácora", "uso": "Cómo usarlo"}
FILAS_VISTA = 20


def _vista_previa(request: Request, conn: Connection, f: dict[str, Any]) -> dict[str, Any]:
    """Vista previa: solo las columnas seleccionadas en el cargue y las filas que cumplen los filtros."""
    visibles = datos.columnas_vista(f)
    filtros, _, _, _ = _estado_explorador(request)
    seleccion = set(visibles) if visibles else None
    ctx: dict[str, Any] = {
        "filtros": filtros, "error": None, "tabla": None, "total_columnas": len(f["columnas"]),
        "columnas_filtro": [c for c in f["columnas"] if seleccion is None or c["name"] in seleccion],
        "query_filtros": urlencode([(k, v) for fl in filtros
                                    for k, v in (("fc", fl.columna), ("fo", fl.operador), ("fv", fl.valor))])}
    try:
        ctx["tabla"] = consultas.leer_tabla(conn, f["capa"], f["nombre"], filtros, limite=FILAS_VISTA,
                                            solo_columnas=visibles)
    except consultas.ConsultaInvalida as e:
        conn.rollback()      # un valor inválido aborta la transacción; lo que sigue la necesita limpia
        ctx["error"] = str(e)
    return ctx


def _contenido_pestana(request: Request, conn: Connection, f: dict[str, Any], pestana: str) -> dict[str, Any]:
    if pestana == "vista":
        return _vista_previa(request, conn, f)
    if pestana == "columnas":
        return {"perfiles": datos.perfil_columnas(conn, f["capa"], f["nombre"])}
    if pestana == "calidad" and f["fuente"]:
        nombre = f["fuente"]["name"]
        return {"cargas": datos.cargas(conn, nombre), "reglas": datos.reglas_ultima_carga(conn, nombre),
                "mintic": calidad_mintic.ultimo(conn, nombre)}
    if pestana == "indicadores":
        return {"kpi": datos.sugerencias_indicadores(conn, f)}
    if pestana == "gobernanza":
        return {"g": datos.gobernanza_ficha(conn, f)}
    if pestana == "bitacora":
        return {"notas": datos.notas(conn, f"{f['capa']}.{f['nombre']}")}
    return {"base": str(request.base_url).rstrip("/")}


@router.get("/datos/{capa}/{nombre}")
def ficha(request: Request, capa: str, nombre: str, con_sesion: bool = Depends(sesion),
          conn: Connection = Depends(conexion)):
    try:
        f = datos.ficha(conn, capa, nombre)
    except consultas.TablaNoExiste:
        return no_encontrado(request, f"El dataset {capa}.{nombre} no existe o ya no está publicado.", con_sesion)
    pestanas = {k: v for k, v in PESTANAS.items() if k != "calidad" or f["fuente"]}
    return render(request, "ficha.html", seccion="catalogo", con_sesion=con_sesion, f=f, pestanas=pestanas,
                  pestana="vista", **_contenido_pestana(request, conn, f, "vista"))


@router.get("/datos/{capa}/{nombre}/{pestana}")
def ficha_pestana(request: Request, capa: str, nombre: str, pestana: str,
                  con_sesion: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    if pestana not in PESTANAS:
        raise HTTPException(404)
    try:
        f = datos.ficha(conn, capa, nombre)
    except consultas.TablaNoExiste:
        raise HTTPException(404) from None
    if pestana == "calidad" and not f["fuente"]:   # solo las tablas con fuente propia tienen cargas y reglas
        raise HTTPException(404)
    if not es_htmx(request):   # enlace directo a una pestaña: se muestra la ficha completa
        return RedirectResponse(f"/datos/{capa}/{nombre}#{pestana}", 303)
    return render(request, f"_pestana_{pestana}.html", f=f, **_contenido_pestana(request, conn, f, pestana))


# ------------------------------------------------------------------------ explorar
def _estado_explorador(request: Request) -> tuple[list[consultas.Filtro], str | None, int, int]:
    q = request.query_params
    filtros = [consultas.Filtro(c, o, v) for c, o, v in zip(q.getlist("fc"), q.getlist("fo"), q.getlist("fv"),
                                                            strict=False) if c]
    try:
        tamano = int(q.get("n", 50))
        pagina = max(1, int(q.get("p", 1)))
    except ValueError:
        tamano, pagina = 50, 1
    return filtros, q.get("orden") or None, (tamano if tamano in TAMANOS_PAGINA else 50), pagina


def _enlace(request: Request, **cambios: Any) -> str:
    """URL actual del explorador con algunos parámetros cambiados (conserva los filtros)."""
    params = [(k, v) for k, v in request.query_params.multi_items() if k not in cambios]
    params += [(k, v) for k, v in cambios.items() if v not in (None, "")]
    return f"{request.url.path}?{urlencode(params)}" if params else request.url.path


@router.get("/explorar")
def explorar_inicio(request: Request, con_sesion: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    return render(request, "explorar_inicio.html", seccion="explorar", con_sesion=con_sesion,
                  items=datos.catalogo(conn))


@router.get("/explorar/{capa}/{nombre}")
def explorar(request: Request, capa: str, nombre: str, con_sesion: bool = Depends(sesion),
             conn: Connection = Depends(conexion)):
    filtros, orden, tamano, pagina = _estado_explorador(request)
    ctx: dict[str, Any] = {"capa": capa, "nombre": nombre, "filtros": filtros, "orden": orden,
                           "tamano": tamano, "pagina": pagina, "tamanos": TAMANOS_PAGINA,
                           "enlace": lambda **c: _enlace(request, **c), "error": None}
    try:
        ctx["tabla"] = consultas.leer_tabla(conn, capa, nombre, filtros, orden, tamano, (pagina - 1) * tamano)
    except consultas.TablaNoExiste:
        return no_encontrado(request, f"El dataset {capa}.{nombre} no existe o ya no está publicado.", con_sesion)
    except consultas.ConsultaInvalida as e:
        conn.rollback()   # un valor inválido aborta la transacción; las consultas siguientes la necesitan limpia
        ctx["error"], ctx["tabla"] = str(e), None
    ctx["paginas"] = max(1, -(-ctx["tabla"]["total"] // tamano)) if ctx["tabla"] else 1
    ctx["query_csv"] = urlencode([(k, v) for k, v in request.query_params.multi_items() if k not in ("p", "n")])
    if es_htmx(request):
        return render(request, "_resultado.html", **ctx)
    f = datos.ficha(conn, capa, nombre)
    return render(request, "explorar.html", seccion="explorar", con_sesion=con_sesion, f=f,
                  items=datos.catalogo(conn), **ctx)


@router.get("/explorar/{capa}/{nombre}/csv")
def explorar_csv(request: Request, capa: str, nombre: str, sep: str = ",",
                 con_sesion: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    filtros, orden, _, _ = _estado_explorador(request)
    separador = ";" if sep == ";" else ","
    try:
        sql, params, encabezado = consultas.preparar_exportacion(conn, capa, nombre, filtros, orden)
    except consultas.TablaNoExiste:
        raise HTTPException(404) from None
    except consultas.ConsultaInvalida as e:
        return Response(str(e), status_code=400, media_type="text/plain; charset=utf-8")
    sufijo = "_excel" if separador == ";" else ""
    return StreamingResponse(
        consultas.transmitir_csv(conn.engine, sql, params, encabezado, separador),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nombre}{sufijo}.csv"'},
    )


# --------------------------------------------------------------------------- salud
@router.get("/gobernanza")
def gobernanza(request: Request, con_sesion: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    return render(request, "gobernanza.html", seccion="gobernanza", con_sesion=con_sesion,
                  **datos.tablero_gobernanza(conn))


@router.get("/salud")
def salud(request: Request, con_sesion: bool = Depends(sesion), conn: Connection = Depends(conexion)):
    fuentes = datos.salud(conn, perfiles=puede_administrar(request))
    activas = [f for f in fuentes if f["enabled"]]
    resumen = {
        "total": len(fuentes),
        "al_dia": sum(f["ultimo_estado"] == "success" for f in activas),
        "atencion": sum(f["ultimo_estado"] in ("success_with_warnings", "failed_quality", "failed") for f in activas),
        "deshabilitadas": len(fuentes) - len(activas),
    }
    return render(request, "salud.html", seccion="salud", con_sesion=con_sesion, fuentes=fuentes, resumen=resumen)
