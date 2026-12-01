"""Frontend web de la plataforma (plantillas Jinja + HTMX, servidas por la app FastAPI)."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .bitacora import router as router_bitacora
from .carga import router as router_carga
from .edicion import router as router_edicion
from .legal import router as router_legal
from .recibo import router as router_recibo
from .rutas import RequiereAceptacion, RequiereIngreso, SinPermiso, render, router
from .usuarios import router as router_usuarios


def instalar_frontend(app: FastAPI) -> None:
    """Monta los archivos estáticos, las páginas y la redirección al formulario de ingreso."""
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
    app.include_router(router)
    app.include_router(router_legal)
    app.include_router(router_carga)
    app.include_router(router_edicion)
    app.include_router(router_bitacora)
    app.include_router(router_usuarios)
    app.include_router(router_recibo)

    @app.exception_handler(SinPermiso)
    async def _sin_permiso(request: Request, exc: SinPermiso) -> Response:
        return render(request, "error.html", 403, titulo="Tu cuenta no tiene permiso para esto",
                      mensaje=exc.mensaje, seccion=None, con_sesion=True)

    def _redirigir(request: Request, url: str) -> Response:
        if request.headers.get("HX-Request") == "true":   # HTMX no sigue redirecciones de página
            return Response(status_code=401, headers={"HX-Redirect": url})
        return RedirectResponse(url, 303)

    @app.exception_handler(RequiereIngreso)
    async def _a_ingresar(request: Request, exc: RequiereIngreso) -> Response:
        return _redirigir(request, f"/ingresar?{urlencode({'siguiente': exc.destino})}")

    @app.exception_handler(RequiereAceptacion)
    async def _a_aceptar(request: Request, exc: RequiereAceptacion) -> Response:
        return _redirigir(request, f"/aceptar?{urlencode({'siguiente': exc.destino})}")
