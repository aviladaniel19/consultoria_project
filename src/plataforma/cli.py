"""Línea de comandos: `plataforma --help`."""
from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Annotated

import typer

from .config import get_settings
from .registry.loader import RegistryError, load_registry

app = typer.Typer(help="Plataforma de datos: registro de fuentes, ingesta y catálogo.", no_args_is_help=True)


@app.callback()
def _salida_segura() -> None:
    # En Windows, con la salida redirigida (archivo, tubería, tarea programada) Python usa
    # cp1252 y caracteres como "✓" rompen el comando: se reemplazan en vez de fallar.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    from . import almacen

    almacen.uso.set(almacen.Uso("cli"))                 # el recibo de AWS anota lo que hace la terminal


def _registry(only_enabled: bool = False):
    try:
        return load_registry(get_settings().sources_dir, only_enabled=only_enabled)
    except RegistryError as e:
        typer.secho(str(e), fg="red", err=True)
        raise typer.Exit(1) from None


@app.command()
def validate() -> None:
    """Valida todos los YAML de sources/ sin tocar la base de datos."""
    reg = _registry()
    for name, src in reg.items():
        estado = "activa" if src.spec.enabled else "deshabilitada"
        typer.echo(f"  ✓ {name:<28} {src.spec.type:<5} {estado}")
    typer.secho(f"{len(reg)} fuente(s) válidas", fg="green")


@app.command("list")
def list_sources() -> None:
    """Lista las fuentes con su configuración principal."""
    for name, src in _registry().items():
        s = src.spec
        inc = s.incremental.cursor_field if s.incremental else "snapshot"
        typer.echo(f"{name:<28} {s.type:<5} incremental={inc:<28} tags={','.join(s.tags)}")


@app.command()
def inspect(name: str, n: Annotated[int, typer.Option("--n", "-n", help="Registros a mostrar")] = 2) -> None:
    """Trae una muestra pequeña de la fuente para ver nombres y formatos reales de los campos."""
    import pandas as pd

    from .ingestion.engine import make_extractor
    from .quality.profiling import infer_schema

    reg = _registry()
    if name not in reg:
        typer.secho(f"fuente desconocida: {name}", fg="red", err=True)
        raise typer.Exit(1)
    spec = reg[name].spec.model_copy(update={"max_records": max(n, 50)})
    if spec.type == "rest" and hasattr(spec.pagination, "page_size"):
        spec = spec.model_copy(update={"pagination": spec.pagination.model_copy(update={"page_size": max(n, 50)})})
    try:
        page = next(iter(make_extractor(spec, None).pages()), [])
    except Exception as e:  # noqa: BLE001
        typer.secho(f"no se pudo leer la fuente: {type(e).__name__}: {e}", fg="red", err=True)
        raise typer.Exit(1) from None
    if not page:
        typer.echo("la fuente no devolvió registros")
        return
    typer.echo(json.dumps(page[:n], indent=2, ensure_ascii=False))
    typer.secho("\nTipos inferidos en la muestra:", bold=True)
    for col, typ in infer_schema(pd.DataFrame.from_records(page)).items():
        typer.echo(f"  {col:<40} {typ}")


@app.command("dbt-sources")
def dbt_sources(
    out: Annotated[str, typer.Option(help="Archivo de salida")] = "transform/models/_fuentes.yml",
) -> None:
    """Genera las declaraciones `source()` de dbt a partir del registro: cada YAML nuevo
    queda disponible en dbt sin escribirlo a mano."""
    from pathlib import Path

    import yaml

    origen = []
    for name, src in _registry().items():
        s = src.spec
        origen.append({
            "name": name,
            "description": s.description,
            "meta": {"tipo": s.type, "llave": s.primary_key, "tags": s.tags,
                     "incremental": s.incremental.cursor_field if s.incremental else None},
            "columns": [{"name": "_record", "description": "Registro crudo (jsonb)"}],
        })
    doc = {
        "version": 2,
        "sources": [
            {"name": "origen", "schema": "origen",
             "description": "Generado por `plataforma dbt-sources`. No editar a mano.", "tables": origen},
            {"name": "meta", "schema": "meta", "description": "Catálogo de la plataforma",
             "tables": [{"name": t} for t in
                        ("sources", "runs", "state", "schema_versions", "column_profiles", "quality_results")]},
        ],
    }
    Path(out).write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    typer.secho(f"{len(origen)} fuente(s) escritas en {out}", fg="green")


@app.command("init-db")
def init_db() -> None:
    """Crea los esquemas origen/estandarizado/analitico/meta y las tablas del catálogo."""
    from .storage.db import bootstrap, get_engine

    bootstrap(get_engine())
    typer.secho("base de datos lista", fg="green")


@app.command("crear-lector")
def crear_lector(
    usuario: Annotated[str, typer.Argument(help="Nombre del usuario: minúsculas, números y guion bajo")],
    clave: Annotated[str, typer.Option(prompt=True, hide_input=True, confirmation_prompt=True,
                                       help="Contraseña; si se omite, se pide sin mostrarla")],
) -> None:
    """Crea (o actualiza) un usuario de PostgreSQL de solo lectura sobre las capas estandarizada y
    analítica, para consultar desde R, Python o el servidor MCP. Del catálogo solo lee la vista
    meta.v_catalogo. Si el usuario ya existía, le quita el acceso al resto de meta."""
    from psycopg import sql
    from sqlalchemy import text

    from .registry.models import SLUG
    from .storage.db import bootstrap, get_engine

    if not SLUG.match(usuario):
        typer.secho("usuario inválido: usa minúsculas, números y guion bajo", fg="red", err=True)
        raise typer.Exit(1)
    engine = get_engine()
    bootstrap(engine)
    rol = sql.Identifier(usuario)
    esquemas = sql.SQL(", ").join(sql.Identifier(s) for s in ("estandarizado", "analitico"))
    with engine.begin() as conn:
        existe = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :u"), {"u": usuario}).first()
        # composición de psycopg: el nombre y la clave van escapados, nunca interpolados como texto
        raw = conn.connection.driver_connection
        accion = "ALTER ROLE {} WITH LOGIN PASSWORD {}" if existe else "CREATE ROLE {} WITH LOGIN PASSWORD {}"
        raw.execute(sql.SQL(accion).format(rol, sql.Literal(clave)))
        raw.execute(sql.SQL("GRANT USAGE ON SCHEMA {}, meta TO {}").format(esquemas, rol))
        # el catálogo guarda estadísticas y errores del dato original: solo se concede la vista
        raw.execute(sql.SQL("REVOKE SELECT ON ALL TABLES IN SCHEMA meta FROM {}").format(rol))
        raw.execute(sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA meta REVOKE SELECT ON TABLES FROM {}").format(rol))
        raw.execute(sql.SQL("GRANT SELECT ON meta.v_catalogo TO {}").format(rol))
        raw.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(esquemas, rol))
        # las tablas que dbt cree después también quedan legibles
        raw.execute(sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} GRANT SELECT ON TABLES TO {}").format(esquemas, rol))
    typer.secho(f"usuario '{usuario}' {'actualizado' if existe else 'creado'} con acceso de solo lectura", fg="green")


@app.command("crear-superadmin")
def crear_superadmin(
    correo: Annotated[str, typer.Option(help="Correo con el que ingresará")],
    nombre: Annotated[str, typer.Option(help="Nombre completo")],
    clave: Annotated[str, typer.Option(prompt="Contraseña (mínimo 12 caracteres)", hide_input=True,
                                       confirmation_prompt=True, help="Si se omite, se pide sin mostrarla")],
) -> None:
    """Crea una cuenta de superadministrador, ya activa. Así se crea la primera; las demás se aprueban desde la web."""
    from . import usuarios
    from .storage.db import bootstrap, get_engine

    engine = get_engine()
    bootstrap(engine)
    try:
        with engine.begin() as conn:
            usuarios.crear(conn, correo, nombre, clave, rol="superadmin")
    except usuarios.ErrorCuenta as e:
        typer.secho(str(e), fg="red", err=True)
        raise typer.Exit(1) from None
    typer.secho(f"superadministrador {correo.strip().lower()} creado. Al ingresar se le pedirá aceptar los textos "
                "legales.", fg="green")


@app.command("restablecer")
def restablecer_cmd(
    correo: Annotated[str, typer.Option(help="Correo de la cuenta")],
    url: Annotated[str, typer.Option(help="Dirección pública de la plataforma, para armar el enlace")] =
        "http://localhost:8000",
) -> None:
    """Genera un enlace de un solo uso para que la cuenta ponga una contraseña nueva (vence en 24 horas). Sirve para un
    superadministrador que olvidó la suya. Entrégalo por un medio privado."""
    from . import usuarios
    from .storage.db import bootstrap, get_engine

    engine = get_engine()
    bootstrap(engine)
    with engine.begin() as conn:
        u = usuarios.por_correo(conn, correo)
        if u is None or u.estado != "activa":
            typer.secho("no hay una cuenta activa con ese correo", fg="red", err=True)
            raise typer.Exit(1)
        token = usuarios.crear_enlace(conn, None, u.id)
    typer.echo(f"{url.rstrip('/')}/restablecer/{token}")


@app.command("usuarios")
def usuarios_cmd(
    estado: Annotated[str | None, typer.Option(help="pendiente, activa, desactivada o rechazada")] = None,
) -> None:
    """Lista las cuentas con su rol, permisos y estado."""
    from sqlalchemy import text

    from . import usuarios
    from .storage.db import bootstrap, get_engine

    engine = get_engine()
    bootstrap(engine)
    with engine.connect() as conn:
        filas = conn.execute(text(
            "SELECT correo, nombre, rol, permisos, estado, vinculo, curso FROM acceso.usuarios "
            "WHERE (CAST(:e AS text) IS NULL OR estado = :e) ORDER BY estado, rol DESC, correo"), {"e": estado}).all()
    for f in filas:
        permisos = f" [{', '.join(f.permisos)}]" if f.permisos else ""
        curso = f" · {f.curso}" if f.curso else ""
        typer.echo(f"{f.estado:<12} {usuarios.NOMBRE_ROL[f.rol]:<19} {f.correo:<34} {f.nombre}{permisos} · "
                   f"{usuarios.VINCULOS[f.vinculo]}{curso}")
    typer.echo(f"{len(filas)} cuenta(s)")


@app.command("desactivar")
def desactivar_cmd(correo: Annotated[str, typer.Option(help="Correo de la cuenta")]) -> None:
    """Desactiva una cuenta: no puede ingresar, se cierran sus sesiones y sus claves de API dejan de servir."""
    from . import usuarios
    from .storage.db import bootstrap, get_engine

    engine = get_engine()
    bootstrap(engine)
    try:
        with engine.begin() as conn:
            u = usuarios.por_correo(conn, correo)
            if u is None:
                raise usuarios.ErrorCuenta("no hay una cuenta con ese correo")
            usuarios.desactivar(conn, None, u.id)
    except usuarios.ErrorCuenta as e:
        typer.secho(str(e), fg="red", err=True)
        raise typer.Exit(1) from None
    typer.secho(f"cuenta {u.correo} desactivada", fg="green")


@app.command("gobernanza")
def gobernanza_cmd() -> None:
    """Revisa el modelo de gobernanza en cada fuente: responsables, licencias, finalidad, datos personales
    sin tratamiento y actualización. Sale con código 1 si hay datos personales publicados sin tratar."""
    from .storage.db import bootstrap, get_engine
    from .web import datos

    engine = get_engine()
    bootstrap(engine)
    with engine.connect() as conn:
        tablero = datos.tablero_gobernanza(conn)
    i = tablero["indicadores"]
    typer.echo(f"{i['sin_pendientes']} de {i['fuentes']} fuentes sin hallazgos automáticos · "
               f"{i['expuestas']} columnas personales sin tratamiento · {i['tratadas']} tratadas")
    for x in tablero["revisiones"]:
        r = x["r"]
        typer.echo("")
        typer.secho(r.fuente, bold=True)
        if r.ok:
            typer.secho("  sin hallazgos automáticos", fg="green")
        for pendiente in r.pendientes:
            typer.secho(f"  - {pendiente}", fg="red" if pendiente.startswith("Datos personales") else "yellow")
    if i["expuestas"]:
        raise typer.Exit(1)


@app.command("cumplimiento")
def cumplimiento_cmd() -> None:
    """Verifica la capa legal: textos versionados, responsable definido, cookies, formularios y terceros declarados.
    Sale con código 1 si hay errores. Los puntos «manual» los decide una persona (Jurídica, oficial de datos)."""
    from . import cumplimiento
    from .storage.db import bootstrap, get_engine

    engine = get_engine()
    bootstrap(engine)
    with engine.connect() as conn:
        hallazgos = cumplimiento.verificar(conn)
    marca = {"ok": ("✓", "green"), "aviso": ("▲", "yellow"), "error": ("✕", "red"), "manual": ("☐", "cyan")}
    for h in hallazgos:
        icono, color = marca[h.nivel]
        typer.secho(f"{icono} {h.titulo}", fg=color, bold=h.nivel == "error")
        if h.detalle:
            typer.echo(f"    {h.detalle}")
        if h.norma and h.nivel != "ok":
            typer.echo(f"    Norma: {h.norma}")
    errores = sum(h.nivel == "error" for h in hallazgos)
    manuales = sum(h.nivel == "manual" for h in hallazgos)
    typer.echo(f"\n{len(hallazgos)} comprobaciones: {errores} con error, {manuales} por decidir una persona.")
    if errores:
        raise typer.Exit(1)


recibo_app = typer.Typer(help="Recibo de AWS: lo que el servicio le pidió al emulador de S3, por sesión.",
                         no_args_is_help=True)
app.add_typer(recibo_app, name="recibo-aws")


def _log_del_emulador() -> str:
    import subprocess

    r = subprocess.run(["docker", "compose", "--profile", "aws", "logs", "--no-color", "--no-log-prefix", "--timestamps",
                        "localstack"], check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=120)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300] or f"docker terminó con código {r.returncode}")
    return r.stdout + r.stderr          # el log del contenedor llega por ambos flujos


@recibo_app.command("conciliar")
def recibo_conciliar(
    endpoint: Annotated[str, typer.Option(help="El emulador visto desde este equipo")] =
        os.environ.get("AWS_ENDPOINT_URL_LOCAL", "http://localhost:4566"),
    logs: Annotated[Path | None, typer.Option(help="Leer el log de este archivo en vez de pedírselo a Docker")] = None,
) -> None:
    """Compara lo que anotó la plataforma con el log del emulador y guarda los conteos de cada sesión. Se ejecuta en
    el equipo donde corre Docker, antes de recrear el emulador: al recrearlo su log se pierde."""
    from . import almacen, costos_aws
    from .storage.db import bootstrap, get_engine

    try:
        texto = logs.read_text(encoding="utf-8", errors="replace") if logs else _log_del_emulador()
    except (OSError, RuntimeError) as e:
        typer.secho(f"No se pudo leer el log del emulador: {e}", fg="red", err=True)
        raise typer.Exit(1) from None
    engine = get_engine()
    bootstrap(engine)
    with engine.begin() as conn:
        resultado = costos_aws.conciliar(conn, texto, almacen.leer_sesion(endpoint))
    sin_sesion = resultado.pop("sin_sesion")
    if not resultado:
        typer.secho("El log no tiene solicitudes de AWS de ninguna sesión registrada.", fg="yellow")
    for sesion, n in resultado.items():
        typer.echo(f"sesión {sesion[:8]}: {n} solicitud(es) en el log del emulador")
    if sin_sesion:
        typer.echo(f"{sin_sesion} solicitud(es) anteriores a la primera sesión registrada no se asignaron.")


@recibo_app.command("sesiones")
def recibo_sesiones() -> None:
    """Lista las sesiones del emulador con su total estimado."""
    from . import costos_aws
    from .storage.db import bootstrap, get_engine

    engine = get_engine()
    bootstrap(engine)
    with engine.connect() as conn:
        filas = costos_aws.sesiones(conn)
        for s in filas:
            r = costos_aws.recibo(conn, s["id"])
            estado = "en curso" if s["en_curso"] else f"hasta {s['fin']:%Y-%m-%d %H:%M}"
            conciliada = {None: "sin conciliar", True: "coincide", False: "con diferencias"}[r.coincide]
            typer.echo(f"{s['id'][:8]}  {s['inicio']:%Y-%m-%d %H:%M} {estado:<22} {s['solicitudes']:>6} solicitudes  "
                       f"{costos_aws.usd(r.total):>16}  {conciliada}")
    if not filas:
        typer.echo("Todavía no hay sesiones del emulador.")


@recibo_app.command("ver")
def recibo_ver(
    sesion: Annotated[str, typer.Argument(help="Número del recibo: el id de la sesión o sus primeros caracteres")],
    region: Annotated[str, typer.Option(help="us-east-1 o sa-east-1")] = "us-east-1",
) -> None:
    """Muestra el recibo de una sesión en texto."""
    from . import costos_aws
    from .storage.db import bootstrap, get_engine

    engine = get_engine()
    bootstrap(engine)
    with engine.connect() as conn:
        ids = [s["id"] for s in costos_aws.sesiones(conn) if s["id"].startswith(sesion)]
        if len(ids) != 1:
            typer.secho("No hay una sesión con ese número." if not ids else "Hay varias: escribe más caracteres.",
                        fg="red", err=True)
            raise typer.Exit(1)
        r = costos_aws.recibo(conn, ids[0], region)
    typer.secho(f"Recibo N.º {r.sesion['id'][:8]} · {r.tarifas.nombre} · {costos_aws.num(r.horas, 1)} horas", bold=True)
    for c in r.conceptos:
        typer.echo(f"  {c.nombre:<40} {costos_aws.cantidad(c):>22} {costos_aws.usd(c.costo):>16}")
    typer.secho(f"  {'Total estimado':<40} {'':>22} {costos_aws.usd(r.total):>16}", bold=True)
    for f in r.por_fuente:
        typer.echo(f"    {f.nombre:<38} {f.solicitudes:>6} solicitudes {costos_aws.usd(f.costo):>16}")
    estado = {None: "sin conciliar", True: "coincide con el log del emulador", False: "difiere del log del emulador"}
    typer.echo(f"  Conciliación: {estado[r.coincide]}")


titular_app = typer.Typer(help="Derechos de los titulares de datos personales: consultar y suprimir los de una persona.",
                          no_args_is_help=True)
app.add_typer(titular_app, name="titular")


@titular_app.command("buscar")
def titular_buscar(
    texto: Annotated[str, typer.Argument(help="Nombre o correo de la persona (mínimo 4 caracteres)")],
) -> None:
    """Muestra dónde guarda la plataforma datos de una persona: su cuenta, autor de notas, contacto de fuentes y
    aceptaciones."""
    from . import cumplimiento, titulares
    from .storage.db import bootstrap, get_engine

    engine = get_engine()
    bootstrap(engine)
    try:
        with engine.connect() as conn:
            c = titulares.buscar(conn, get_settings().sources_dir, texto)
            aceptaciones = {cuenta["correo"]: cumplimiento.estado(conn, f"u{cuenta['id']}") for cuenta in c.cuentas}
    except titulares.BusquedaMuyCorta as e:
        typer.secho(str(e), fg="red", err=True)
        raise typer.Exit(1) from None
    for cuenta in c.cuentas:
        typer.echo(f"cuenta {cuenta['correo']} · {cuenta['nombre']} · {cuenta['rol']} · {cuenta['estado']} · "
                   f"creada {cuenta['creada_en'][:10]}")
    for n in c.notas_autor:
        typer.echo(f"nota {n['id']:>5} · {n['tabla']} · autor «{n['autor']}» · {n['creada_en'][:10]}")
    for n in c.notas_texto:
        typer.echo(f"nota {n['id']:>5} · {n['tabla']} · aparece dentro del texto de la nota (revísala a mano)")
    for f in c.fuentes:
        typer.echo(f"fuente {f['fuente']} · {', '.join(f['campos'])}")
    for correo, docs in aceptaciones.items():
        for doc, e in docs.items():
            typer.echo(f"aceptación · {correo} · {doc} versión {e['version']} · {e['accion']} · {e['cuando'][:19]}")
    if c.vacia() and not aceptaciones:
        typer.echo("Sin coincidencias.")


@titular_app.command("suprimir")
def titular_suprimir(
    texto: Annotated[str, typer.Argument(help="Nombre o correo de la persona (mínimo 4 caracteres)")],
    si: Annotated[bool, typer.Option("--si", help="Aplicar los cambios; sin esto solo muestra lo que cambiaría")] = False,
) -> None:
    """Retira a una persona: su nombre en las notas pasa a «Autor retirado», se quita su dato de contacto de las fuentes y,
    si el texto es exactamente el correo de una cuenta, se borra la cuenta con sus sesiones y claves. No toca el registro
    de aceptaciones, que es la prueba de la autorización."""
    from . import titulares
    from .storage.db import bootstrap, get_engine

    engine = get_engine()
    bootstrap(engine)
    try:
        with engine.begin() as conn:
            c = titulares.buscar(conn, get_settings().sources_dir, texto) if not si else \
                titulares.suprimir(conn, get_settings().sources_dir, texto)
    except ValueError as e:              # búsqueda muy corta o último superadministrador
        typer.secho(str(e), fg="red", err=True)
        raise typer.Exit(1) from None
    verbo = "Se retiró" if si else "Se retiraría"
    typer.echo(f"{verbo}: {len(c.notas_autor)} nota(s) como autor; {len(c.fuentes)} fuente(s) con dato de contacto; "
               f"{len(c.cuentas_a_borrar)} cuenta(s).")
    if otras := [x for x in c.cuentas if x not in c.cuentas_a_borrar]:
        typer.secho(f"{len(otras)} cuenta(s) coinciden por nombre o en parte del correo y no se tocan: repite con su "
                    "correo exacto para borrarlas.", fg="yellow")
    if c.notas_texto:
        typer.secho(f"{len(c.notas_texto)} nota(s) lo mencionan dentro de su texto: edítalas desde la bitácora.", fg="yellow")
    if c.fuentes and si:
        typer.secho("Las fuentes quedaron sin ese dato: la página Gobernanza las marcará si les falta responsable.", fg="yellow")
    if not si and not c.vacia():
        typer.echo("No se cambió nada. Repite el comando con --si para aplicarlo.")
    if si:
        typer.echo("Anota la solicitud y la fecha de respuesta en tu registro de consultas y reclamos (10 y 15 días hábiles).")


@app.command()
def ingest(
    name: Annotated[str | None, typer.Argument(help="Fuente a cargar; omitir con --all")] = None,
    all_: Annotated[bool, typer.Option("--all", help="Cargar todas las fuentes activas")] = False,
    full_refresh: Annotated[bool, typer.Option(help="Ignorar el cursor guardado")] = False,
    verbose: Annotated[bool, typer.Option("-v")] = False,
) -> None:
    """Ejecuta la ingesta de una fuente o de todas las activas."""
    from .ingestion.engine import run_source
    from .storage.db import bootstrap, get_engine

    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING, format="%(levelname)s %(message)s")
    reg = _registry(only_enabled=all_)
    if all_:
        targets = list(reg.values())
    elif name in reg:
        targets = [reg[name]]
    else:
        typer.secho("indica una fuente válida o usa --all", fg="red", err=True)
        raise typer.Exit(1)

    engine = get_engine()
    bootstrap(engine)
    failed = False
    for src in targets:
        r = run_source(engine, src.spec, full_refresh=full_refresh)
        color = {"success": "green", "success_with_warnings": "yellow"}.get(r.status, "red")
        typer.secho(f"{r.source:<28} {r.status:<22} extraídos={r.extracted:<7} cargados={r.loaded:<7} "
                    f"cursor={r.cursor_after}", fg=color)
        if r.schema_changes.get("added") or r.schema_changes.get("retyped"):
            typer.echo(f"    esquema v{r.schema_version}: {r.schema_changes}")
        if r.failed_checks:
            typer.echo(f"    reglas incumplidas: {', '.join(r.failed_checks)}")
        if r.error:
            typer.echo(f"    error: {r.error}")
        failed |= r.status == "failed"
    raise typer.Exit(1 if failed else 0)


if __name__ == "__main__":
    app()
