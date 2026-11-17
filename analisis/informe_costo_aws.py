"""Informe de uso y costo del S3 simulado (LocalStack), como dashboard HTML.

El emulador no factura nada. Este script mide lo que hizo la prueba (objetos del bucket, solicitudes que
quedaron en el log de LocalStack y memoria de los contenedores) y calcula cuánto costaría lo mismo en
AWS real con las tarifas públicas de S3. Genera un solo archivo HTML, sin conexión ni dependencias.

Uso (desde la raíz del proyecto, con el emulador encendido: iniciar.bat aws):
    python analisis/informe_costo_aws.py                  # escribe analisis/informes/costo_s3.html
    python analisis/informe_costo_aws.py --abrir          # y lo abre en el navegador
    python analisis/informe_costo_aws.py --desde 2026-11-17T03:00   # solo las solicitudes desde esa hora local
    python analisis/informe_costo_aws.py --logs registro.txt        # lee las solicitudes de un archivo de log
    python analisis/informe_costo_aws.py --fuentes 50 --mb 20       # otro escenario para la proyección

Las tarifas son las de S3 Standard (primer tramo de volumen) de la lista de precios pública de AWS,
descargada el 2026-11-17. Para actualizarlas, cambia TARIFAS.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import webbrowser
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = Path(__file__).resolve().parent / "informes" / "costo_s3.html"

# --------------------------------------------------------------------------------------------------
# Tarifas (USD). Fuente: https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonS3/current/<región>/index.json
# y .../AWSDataTransfer/current/index.json, descargadas el 2026-11-17. S3 Standard, primer tramo de volumen.
# --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Tarifas:
    region: str
    nombre: str
    almacenamiento_gb_mes: float  # por GB-mes (primeros 50 TB)
    put_list_por_mil: float  # PUT, COPY, POST o LIST, por cada 1.000 solicitudes
    get_por_mil: float  # GET y todas las demás, por cada 1.000 solicitudes (la lista las da por 10.000)
    salida_gb: float  # transferencia de salida a internet, por GB (primeros 10 TB)


TARIFAS = {
    t.region: t
    for t in (
        Tarifas("us-east-1", "Virginia del Norte (us-east-1)", 0.023, 0.005, 0.0004, 0.09),
        Tarifas("sa-east-1", "São Paulo (sa-east-1)", 0.0405, 0.007, 0.00056, 0.15),
    )
}
REGION_PREDETERMINADA = "us-east-1"
TARIFAS_FECHA = "2026-11-17"
# Los primeros GB de salida al mes son gratis para toda la cuenta de AWS (nivel gratuito global).
SALIDA_GRATIS_GB = 100

# Lo que hace la plataforma al actualizar una fuente: sube la versión nueva (PutObject) y la lee para cargarla
# (HeadObject + GetObject). Es el patrón que se ve en el log de la prueba.
PUT_POR_ACTUALIZACION = 1
GET_POR_ACTUALIZACION = 2

GRUPOS = {
    "put_list": "PUT, COPY, POST y LIST",
    "get": "GET y otras",
    "gratis": "DELETE y cancelaciones (gratis)",
}


def clasificar(operacion: str) -> str:
    """Tipo de cobro de una operación de S3: PUT/COPY/POST/LIST, GET y las demás, o gratis (DELETE/cancelar)."""
    if operacion.startswith(("Delete", "Abort", "Cancel")):
        return "gratis"
    if operacion.startswith(("Put", "Copy", "Post", "List", "Create", "Upload", "Complete")):
        return "put_list"
    return "get"


# --------------------------------------------------------------------------------------------------
# Formato (es-CO: coma decimal, punto de miles, sin separador en cuatro cifras)
# --------------------------------------------------------------------------------------------------


def num(x: float, dec: int = 0) -> str:
    s = f"{x:,.{dec}f}"
    if abs(x) < 10000:
        s = s.replace(",", "")
    return s.replace(",", "_").replace(".", ",").replace("_", ".")


def usd(v: float) -> str:
    if v == 0:
        return "US$ 0,00"
    if v >= 0.01:
        return f"US$ {num(v, 2)}"
    if v < 0.000001:
        return "< US$ 0,000001"
    dec = max(4, len(f"{v:.6f}".rstrip("0").split(".")[1]))
    return f"US$ {num(round(v, 6), dec)}"


def usd_tarifa(v: float) -> str:
    """Una tarifa con todos sus decimales (0,023; 0,0405; 0,00056), no redondeada a centavos."""
    dec = max(2, len(f"{v:.5f}".rstrip("0").split(".")[1]))
    return f"US$ {num(v, dec)}"


def cantidad(c: Concepto) -> str:
    if c.unidad == "GB-mes":
        return "< 0,001 GB-mes" if 0 < c.cantidad < 0.001 else f"{num(c.cantidad, 3)} GB-mes"
    if c.unidad == "GB":
        return f"{num(c.cantidad, 2)} GB"
    return solicitudes(c.cantidad)


def solicitudes(n: float) -> str:
    return f"{num(n)} solicitud" if n == 1 else f"{num(n)} solicitudes"


def tam(n: float) -> str:
    if n < 1024:
        return f"{num(n)} B"
    for unidad, base in (("KB", 1024), ("MB", 1024**2), ("GB", 1024**3)):
        if n < base * 1024 or unidad == "GB":
            return f"{num(n / base, 1 if n / base >= 10 else 2)} {unidad}"
    return f"{num(n)} B"


def esc(texto: object) -> str:
    return html.escape(str(texto), quote=True)


# --------------------------------------------------------------------------------------------------
# Log de solicitudes de LocalStack
# --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Evento:
    momento: datetime | None
    servicio: str
    operacion: str
    estado: int


_LINEA = re.compile(r"^(?:(?P<ts>\d{4}-\d\d-\d\dT[\d:.]+Z)\s+)?.*?\bAWS (?P<svc>[\w-]+)\.(?P<op>\w+) => (?P<st>\d{3})")
_MOMENTO = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?Z$")


def _momento(texto: str | None) -> datetime | None:
    m = _MOMENTO.match(texto or "")
    if not m:
        return None
    micro = (m.group(2) or "0")[:6].ljust(6, "0")  # Docker da nanosegundos; datetime solo llega a microsegundos
    return datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(microsecond=int(micro), tzinfo=UTC)


def parsear_logs(texto: str) -> list[Evento]:
    """Una línea «AWS s3.PutObject => 200» por solicitud; la hora la pone `docker compose logs --timestamps`."""
    eventos = []
    for linea in texto.splitlines():
        m = _LINEA.match(linea)
        if m:
            eventos.append(Evento(_momento(m["ts"]), m["svc"], m["op"], int(m["st"])))
    return eventos


@dataclass
class Solicitudes:
    total: int = 0
    por_operacion: list[tuple[str, int, str]] = field(default_factory=list)  # (operación, n, grupo), de mayor a menor
    por_grupo: dict[str, int] = field(default_factory=lambda: {g: 0 for g in GRUPOS})
    errores: int = 0
    otros_servicios: dict[str, int] = field(default_factory=dict)
    primero: datetime | None = None
    ultimo: datetime | None = None


def resumir(eventos: list[Evento]) -> Solicitudes:
    s3 = [e for e in eventos if e.servicio == "s3"]
    r = Solicitudes(total=len(s3), errores=sum(1 for e in s3 if e.estado >= 400))
    for op, n in Counter(e.operacion for e in s3).most_common():
        g = clasificar(op)
        r.por_operacion.append((op, n, g))
        r.por_grupo[g] += n
    r.otros_servicios = dict(Counter(e.servicio for e in eventos if e.servicio != "s3"))
    horas = [e.momento for e in s3 if e.momento]
    if horas:
        r.primero, r.ultimo = min(horas), max(horas)
    return r


INTERVALOS = ((10, "10 segundos"), (30, "30 segundos"), (60, "1 minuto"), (300, "5 minutos"), (900, "15 minutos"),
              (3600, "1 hora"), (21600, "6 horas"), (86400, "1 día"))


@dataclass
class Columna:
    inicio: datetime
    cuentas: dict[str, int]

    @property
    def total(self) -> int:
        return sum(self.cuentas.values())


def linea_de_tiempo(eventos: list[Evento], max_columnas: int = 40) -> tuple[str, int, list[Columna]] | None:
    """Solicitudes por intervalo, con el intervalo más fino que no pase de `max_columnas` columnas."""
    con_hora = [e for e in eventos if e.servicio == "s3" and e.momento]
    if not con_hora:
        return None
    ini = min(e.momento for e in con_hora).timestamp()
    fin = max(e.momento for e in con_hora).timestamp()
    nombre, seg = INTERVALOS[-1][1], INTERVALOS[-1][0]
    for s, n in INTERVALOS:
        if int(fin // s) - int(ini // s) + 1 <= max_columnas:
            nombre, seg = n, s
            break
    primero, ultimo = int(ini // seg), int(fin // seg)
    columnas = [Columna(datetime.fromtimestamp(i * seg, UTC), {g: 0 for g in GRUPOS})
                for i in range(primero, ultimo + 1)]
    for e in con_hora:
        columnas[int(e.momento.timestamp() // seg) - primero].cuentas[clasificar(e.operacion)] += 1
    return nombre, seg, columnas


# --------------------------------------------------------------------------------------------------
# Costos
# --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Concepto:
    clave: str
    nombre: str
    cantidad: float
    unidad: str
    tarifa: str
    costo: float


def calcular(t: Tarifas, *, put_list: float, get: float, gratis: float = 0, gb_almacenados: float,
             gb_salida: float = 0) -> list[Concepto]:
    cobrable = max(0.0, gb_salida - SALIDA_GRATIS_GB)
    return [
        Concepto("almacenamiento", "Almacenamiento", gb_almacenados, "GB-mes", f"{usd_tarifa(t.almacenamiento_gb_mes)} por GB-mes",
                 gb_almacenados * t.almacenamiento_gb_mes),
        Concepto("put_list", GRUPOS["put_list"], put_list, "solicitudes", f"{usd_tarifa(t.put_list_por_mil)} por 1.000",
                 put_list / 1000 * t.put_list_por_mil),
        Concepto("get", GRUPOS["get"], get, "solicitudes", f"{usd_tarifa(t.get_por_mil)} por 1.000", get / 1000 * t.get_por_mil),
        Concepto("gratis", "DELETE y cancelaciones", gratis, "solicitudes", "gratis", 0.0),
        Concepto("salida", "Transferencia de salida a internet", gb_salida, "GB",
                 f"{usd_tarifa(t.salida_gb)} por GB", cobrable * t.salida_gb),
    ]


@dataclass(frozen=True)
class Escenario:
    fuentes: int = 20  # archivos que la plataforma guarda en S3
    mb_por_archivo: float = 5.0
    actualizaciones_mes: int = 4  # veces al mes que se sube y se vuelve a leer cada archivo
    fuera_de_aws: bool = True  # la API corre fuera de AWS (p. ej. Render): lo que lee de S3 sale por internet


def proyectar(t: Tarifas, e: Escenario) -> list[Concepto]:
    actualizaciones = e.fuentes * e.actualizaciones_mes
    return calcular(
        t,
        put_list=actualizaciones * PUT_POR_ACTUALIZACION,
        get=actualizaciones * GET_POR_ACTUALIZACION,
        gb_almacenados=e.fuentes * e.mb_por_archivo / 1024,
        gb_salida=actualizaciones * e.mb_por_archivo / 1024 if e.fuera_de_aws else 0,
    )


def total(conceptos: list[Concepto]) -> float:
    return sum(c.costo for c in conceptos)


# --------------------------------------------------------------------------------------------------
# Recolección: bucket, log de LocalStack, contenedores
# --------------------------------------------------------------------------------------------------


def listar_objetos(bucket: str, endpoint: str) -> list[dict]:
    import boto3  # solo hace falta para leer el bucket

    cliente = boto3.client(
        "s3", endpoint_url=endpoint, region_name=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "test"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "test"),
    )
    objetos = []
    for pagina in cliente.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for o in pagina.get("Contents", []):
            objetos.append({"clave": o["Key"], "bytes": o["Size"], "modificado": o["LastModified"],
                            "clase": o.get("StorageClass", "STANDARD")})
    return objetos


def _docker(*args: str) -> str:
    r = subprocess.run(["docker", *args], check=False, cwd=RAIZ, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=90)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300] or f"docker terminó con código {r.returncode}")
    return r.stdout + r.stderr  # el log del contenedor llega por ambos flujos


def leer_logs_docker() -> str:
    return _docker("compose", "--profile", "aws", "logs", "--no-color", "--no-log-prefix", "--timestamps", "localstack")


_UNIDADES = {"B": 1, "KB": 1000, "KIB": 1024, "MB": 1000**2, "MIB": 1024**2, "GB": 1000**3, "GIB": 1024**3}


def _a_bytes(texto: str) -> float:
    m = re.match(r"\s*([\d.,]+)\s*([A-Za-z]+)", texto)
    return float(m[1].replace(",", ".")) * _UNIDADES.get(m[2].upper(), 1) if m else 0.0


def leer_recursos() -> list[dict]:
    ids = _docker("compose", "--profile", "aws", "ps", "-q").split()
    if not ids:
        return []
    salida = _docker("stats", "--no-stream", "--format", "{{json .}}", *ids)
    recursos = []
    for linea in salida.splitlines():
        if not linea.startswith("{"):
            continue
        d = json.loads(linea)
        nombre = d["Name"].removeprefix(RAIZ.name.lower() + "-").removesuffix("-1")
        recursos.append({"nombre": nombre, "bytes": _a_bytes(d["MemUsage"].split("/")[0]),
                         "cpu": d["CPUPerc"], "porcentaje_memoria": d["MemPerc"]})
    return sorted(recursos, key=lambda r: -r["bytes"])


# --------------------------------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------------------------------

CSS = """
:root {
  color-scheme: light dark;
  --fondo: light-dark(#f9f9f7, #0d0d0d);
  --superficie: light-dark(#fcfcfb, #1a1a19);
  --tinta: light-dark(#0b0b0b, #f0efec);
  --tinta-2: light-dark(#52514e, #c3c2b7);
  --rejilla: light-dark(#e1e0d9, #2c2c2a);
  --eje: light-dark(#c3c2b7, #383835);
  --borde: light-dark(rgb(11 11 11 / .10), rgb(255 255 255 / .10));
  --pista: light-dark(#cde2fb, #0d366b);
  --s1: light-dark(#2a78d6, #3987e5);
  --s2: light-dark(#eb6834, #d95926);
  --s3: light-dark(#1baf7a, #199e70);
  --critico: #d03b3b;
  --bien: light-dark(#006300, #0ca30c);
  accent-color: var(--s1);
}
*, *::before, *::after { box-sizing: border-box; }
[hidden] { display: none !important; }
body { margin: 0; background: var(--fondo); color: var(--tinta); font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
.pagina { max-inline-size: 1180px; margin-inline: auto; padding: 24px 16px 56px; display: grid; gap: 20px; }
h1 { font-size: 1.5rem; line-height: 1.25; margin: 0; }
h2 { font-size: 1.0625rem; margin: 0 0 4px; }
p { margin: 0; }
.sub, .nota { color: var(--tinta-2); font-size: .875rem; }
.cabecera { display: grid; gap: 4px; }
.tarjeta { background: var(--superficie); border: 1px solid var(--borde); border-radius: 12px; padding: 16px 20px; min-inline-size: 0; }
.filtros { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; }
.campo { display: grid; gap: 4px; font-size: .875rem; color: var(--tinta-2); }
select, input[type=number] { font: inherit; color: var(--tinta); background: var(--superficie); border: 1px solid var(--eje); border-radius: 8px; padding: 6px 10px; min-block-size: 40px; }
input[type=number] { inline-size: 9rem; }
input:user-invalid { border-color: var(--critico); }
.aviso { border-inline-start: 4px solid var(--critico); }
.aviso p::before { content: "\\26A0\\FE0E  "; }

.kpis { display: grid; gap: 12px; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); }
@media (min-width: 900px) { .kpis { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
.kpi-etiqueta { font-size: .875rem; color: var(--tinta-2); }
.kpi-valor { font-size: 1.75rem; font-weight: 600; line-height: 1.2; margin-block: 2px; }
.kpi-sub { font-size: .8125rem; color: var(--tinta-2); }
.hero .kpi-valor { font-size: clamp(3rem, 8vw, 4rem); line-height: 1.05; margin-block: 6px; }
@media (min-width: 900px) { .hero { grid-column: span 2; grid-row: span 2; display: flex; flex-direction: column; justify-content: center; } }

.cuadricula { display: grid; gap: 20px; align-items: start; grid-template-columns: repeat(auto-fit, minmax(min(100%, 460px), 1fr)); }
figure { margin: 0; }
figcaption { color: var(--tinta-2); font-size: .875rem; margin-block-end: 12px; }
.leyenda { list-style: none; margin: 0 0 12px; padding: 0; display: flex; flex-wrap: wrap; gap: 4px 16px; font-size: .8125rem; color: var(--tinta-2); }
.leyenda li { display: flex; align-items: center; gap: 6px; }
.leyenda i { inline-size: 12px; block-size: 12px; border-radius: 3px; background: var(--c); }
[data-g=put_list] { --c: var(--s1); }
[data-g=get] { --c: var(--s2); }
[data-g=gratis] { --c: var(--s3); }
[data-g=memoria] { --c: var(--s1); }

.barras { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
.barras li { display: grid; grid-template-columns: minmax(6rem, 11rem) minmax(0, 1fr) auto; align-items: center; gap: 4px 12px; }
.barras .nombre { font-size: .875rem; color: var(--tinta-2); overflow-wrap: anywhere; }
.barras .valor { font-size: .875rem; font-variant-numeric: tabular-nums; text-align: end; }
.barras .pista { display: grid; align-items: center; min-block-size: 24px; }
.barra { inline-size: calc(var(--w) * 1%); min-inline-size: 4px; block-size: 16px; background: var(--c); border-start-end-radius: 4px; border-end-end-radius: 4px; }
@media (max-width: 560px) {
  .barras li { grid-template-columns: minmax(0, 1fr) auto; }
  .barras .nombre { grid-column: 1 / -1; }
}
.barra:hover, .barra:focus-visible, .pila i:hover { filter: brightness(1.15); }
:focus-visible { outline: 2px solid var(--tinta); outline-offset: 2px; }

.linea { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: 8px; }
.ejey { display: flex; flex-direction: column-reverse; justify-content: space-between; block-size: 160px; font-size: .75rem; color: var(--tinta-2); text-align: end; line-height: 1; font-variant-numeric: tabular-nums; }
.plot { position: relative; block-size: 160px; border-block-end: 1px solid var(--eje); display: flex; align-items: stretch; gap: 2px; }
.plot::before { content: ""; position: absolute; inset: 0; pointer-events: none;
  background: linear-gradient(var(--rejilla), var(--rejilla)) 0 0 / 100% 1px no-repeat, linear-gradient(var(--rejilla), var(--rejilla)) 0 50% / 100% 1px no-repeat; }
.col { position: relative; flex: 1 1 0; max-inline-size: 24px; min-inline-size: 4px; display: flex; align-items: flex-end; }
.pila { inline-size: 100%; block-size: calc(var(--h) * 1%); display: flex; flex-direction: column-reverse; gap: 2px; }
.pila i { flex: var(--n) 1 0; background: var(--c); min-block-size: 2px; }
.pila i:last-child { border-start-start-radius: 4px; border-start-end-radius: 4px; }
.ejex { grid-column: 2; display: flex; justify-content: space-between; font-size: .75rem; color: var(--tinta-2); margin-block-start: 6px; }

details { margin-block-start: 12px; }
summary { cursor: pointer; font-size: .875rem; color: var(--tinta-2); }

.tabla-marco { overflow: auto; max-inline-size: 100%; container-type: inline-size; margin-block-start: 8px; border-radius: 8px; }
.tabla-marco.larga { max-block-size: min(420px, 80vh); }
table { inline-size: 100%; border-collapse: separate; border-spacing: 0; font-size: .875rem; }
/* El título de cada tabla ya está en el encabezado de su tarjeta; el caption queda solo para lectores de pantalla. */
caption { position: absolute; inline-size: 1px; block-size: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
th, td { text-align: start; padding: 8px 12px; border-block-end: 1px solid var(--rejilla); vertical-align: top; }
thead th { position: sticky; inset-block-start: 0; z-index: 1; background: var(--superficie); border-block-end-color: var(--eje); color: var(--tinta-2); font-weight: 600; }
td.n, th.n { text-align: end; font-variant-numeric: tabular-nums; white-space: nowrap; }
td.clave { max-inline-size: 36ch; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
tfoot td { font-weight: 600; border-block-end: 0; }
@container (width < 440px) {
  table, thead, tbody, tfoot, tr, th, td { display: block; }
  thead { display: none; }
  tr { margin-block-end: 12px; border: 1px solid var(--rejilla); border-radius: 8px; }
  td { display: flex; justify-content: space-between; gap: 12px; border-block-end: 1px solid var(--rejilla); text-align: end; }
  td::before { content: attr(data-label); color: var(--tinta-2); text-align: start; }
  td.clave { max-inline-size: none; overflow-wrap: anywhere; }
}

.proy { display: grid; gap: 16px; }
.entradas { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px 16px; align-items: end; }
.entradas input[type=number] { inline-size: 100%; }
.casilla { grid-column: 1 / -1; display: flex; align-items: center; gap: 8px; min-block-size: 40px; font-size: .875rem; }
.casilla input { inline-size: 18px; block-size: 18px; }
.total-mes { font-size: 2rem; font-weight: 600; line-height: 1.1; }
.vacio { color: var(--tinta-2); padding-block: 8px; }
ul.notas { margin: 8px 0 0; padding-inline-start: 1.2em; display: grid; gap: 6px; color: var(--tinta-2); font-size: .875rem; }

#tip { position: fixed; z-index: 10; pointer-events: none; max-inline-size: 280px; padding: 8px 10px; border-radius: 8px;
  background: var(--tinta); color: var(--superficie); font-size: .8125rem; box-shadow: 0 4px 16px rgb(0 0 0 / .25); }
#tip strong { display: block; font-size: .9375rem; }
#tip i { display: inline-block; inline-size: 12px; block-size: 3px; border-radius: 2px; margin-inline-end: 6px; vertical-align: middle; background: var(--c); }
"""

JS = """
(() => {
  const D = JSON.parse(document.getElementById("datos").textContent);
  const fmt = (v, dec) => new Intl.NumberFormat("es-CO", { minimumFractionDigits: dec, maximumFractionDigits: dec }).format(v);
  const usd = (v) => {
    if (v === 0) return "US$ 0,00";
    if (v >= 0.01) return "US$ " + fmt(v, 2);
    if (v < 0.000001) return "< US$ 0,000001";
    const dec = Math.max(4, v.toFixed(6).replace(/0+$/, "").split(".")[1].length);
    return "US$ " + fmt(Number(v.toFixed(6)), dec);
  };
  const tarifa = (v) => "US$ " + fmt(v, Math.max(2, v.toFixed(5).replace(/0+$/, "").split(".")[1].length));
  const region = document.getElementById("region");
  const $ = (id) => document.getElementById(id);
  const leer = (id) => { const v = parseFloat($(id).value); return Number.isFinite(v) && v >= 0 ? v : 0; };

  function proyectar() {
    const t = D.tarifas[region.value];
    const fuentes = leer("p-fuentes"), mb = leer("p-mb"), act = leer("p-act") * fuentes;
    const gb = fuentes * mb / 1024;
    const gbSalida = $("p-fuera").checked ? act * mb / 1024 : 0;
    const filas = {
      alm: [gb, gb * t.almacenamiento_gb_mes, tarifa(t.almacenamiento_gb_mes) + " por GB-mes", (gb > 0 && gb < 0.001 ? "< 0,001" : fmt(gb, 3)) + " GB-mes"],
      put: [0, act * D.put_por_actualizacion / 1000 * t.put_list_por_mil, tarifa(t.put_list_por_mil) + " por 1.000", fmt(act * D.put_por_actualizacion, 0) + " solicitudes"],
      get: [0, act * D.get_por_actualizacion / 1000 * t.get_por_mil, tarifa(t.get_por_mil) + " por 1.000", fmt(act * D.get_por_actualizacion, 0) + " solicitudes"],
      sal: [0, Math.max(0, gbSalida - D.salida_gratis_gb) * t.salida_gb, tarifa(t.salida_gb) + " por GB", fmt(gbSalida, 2) + " GB"],
    };
    let suma = 0;
    for (const [k, [, costo, tarifa, cantidad]] of Object.entries(filas)) {
      $("r-" + k + "-cant").textContent = cantidad;
      $("r-" + k + "-tarifa").textContent = tarifa;
      $("r-" + k + "-costo").textContent = usd(costo);
      suma += costo;
    }
    $("r-total").textContent = usd(suma);
    $("p-total").textContent = usd(suma);
    $("p-region").textContent = t.nombre;
  }

  function aplicarRegion() {
    document.querySelectorAll("[data-region]").forEach((e) => { e.hidden = e.dataset.region !== region.value; });
    proyectar();
  }
  region.addEventListener("change", aplicarRegion);
  document.querySelectorAll(".proy input").forEach((i) => i.addEventListener("input", proyectar));
  aplicarRegion();

  // Tooltip: un solo elemento que sigue al puntero o al foco. Todo lo que muestra también está en las tablas.
  const tip = $("tip");
  const ocultar = () => { tip.hidden = true; };
  function mostrar(el, x, y) {
    tip.querySelector("strong").textContent = el.dataset.tipV;
    tip.querySelector("span").textContent = el.dataset.tipL;
    tip.style.setProperty("--c", "var(" + (el.dataset.tipC || "--s1") + ")");
    tip.hidden = false;
    const r = tip.getBoundingClientRect();
    tip.style.left = Math.max(8, Math.min(x + 14, innerWidth - r.width - 8)) + "px";
    tip.style.top = Math.max(8, Math.min(y - r.height - 10, innerHeight - r.height - 8)) + "px";
  }
  document.addEventListener("pointermove", (e) => {
    const el = e.target.closest("[data-tip-v]");
    el ? mostrar(el, e.clientX, e.clientY) : ocultar();
  });
  document.documentElement.addEventListener("pointerleave", ocultar);
  document.addEventListener("focusin", (e) => {
    const el = e.target.closest("[data-tip-v]");
    if (el) { const r = el.getBoundingClientRect(); mostrar(el, r.left + r.width / 2, r.top); }
  });
  document.addEventListener("focusout", ocultar);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") ocultar(); });
})();
"""


def _hora(m: datetime, seg: int = 60, con_fecha: bool = False) -> str:
    local = m.astimezone()
    formato = "%d/%m %H:%M" if con_fecha else "%H:%M"
    if seg < 60:
        formato += ":%S"
    return local.strftime(formato)


def _duracion(td: timedelta) -> str:
    s = int(td.total_seconds())
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60} s"
    return f"{s // 3600} h {s % 3600 // 60} min"


def _techo(mx: int) -> int:
    if mx <= 10:
        return max(2, mx + mx % 2)
    e = 10 ** (len(str(mx)) - 1)
    return -(-mx // e) * e


CLASE_N = ' class="n"'
SERIE = {"put_list": 1, "get": 2, "gratis": 3}  # color de cada tipo de cobro (--s1, --s2, --s3)


def _vacio(texto: str) -> str:
    return f'<p class="vacio">{esc(texto)}</p>'


def _kpi(etiqueta: str, valor: str, sub: str, clase: str = "") -> str:
    """`valor` y `sub` son HTML ya escapado."""
    return (f'<div class="tarjeta kpi {clase}"><p class="kpi-etiqueta">{esc(etiqueta)}</p>'
            f'<p class="kpi-valor">{valor}</p><p class="kpi-sub">{sub}</p></div>')


def _por_region(contenido: dict[str, str]) -> str:
    return "".join(f'<span data-region="{r}"{"" if r == REGION_PREDETERMINADA else " hidden"}>{c}</span>'
                   for r, c in contenido.items())


def _tabla(titulo_id: str, titulo: str, columnas: list[tuple[str, bool]], filas: list[list[str]],
           pie: list[str] | None = None, clase_clave: int | None = None, larga: bool = False) -> str:
    """Tabla con marco desplazable (con altura máxima si es `larga`). Los valores de `filas` y `pie` llegan ya escapados."""
    cab = "".join(f'<th scope="col"{CLASE_N if n else ""}>{esc(c)}</th>' for c, n in columnas)
    cuerpo = []
    for fila in filas:
        celdas = []
        for i, (valor, (nombre, n)) in enumerate(zip(fila, columnas)):
            clases = " ".join(c for c in ("n" if n else "", "clave" if i == clase_clave else "") if c)
            atributo = f' class="{clases}"' if clases else ""
            celdas.append(f'<td{atributo} data-label="{esc(nombre)}">{valor}</td>')
        cuerpo.append(f"<tr>{''.join(celdas)}</tr>")
    pie_html = ""
    if pie:
        celdas = "".join(f'<td{CLASE_N if columnas[i][1] else ""} data-label="{esc(columnas[i][0])}">{v}</td>'
                         for i, v in enumerate(pie))
        pie_html = f"<tfoot><tr>{celdas}</tr></tfoot>"
    return (f'<div class="tabla-marco{" larga" if larga else ""}" tabindex="0" role="region" aria-labelledby="{titulo_id}">'
            f'<table><caption id="{titulo_id}">{esc(titulo)}</caption><thead><tr>{cab}</tr></thead>'
            f'<tbody>{"".join(cuerpo)}</tbody>{pie_html}</table></div>')


def _leyenda() -> str:
    return '<ul class="leyenda">' + "".join(f'<li data-g="{g}"><i></i>{esc(n)}</li>' for g, n in GRUPOS.items()) + "</ul>"


def _html_operaciones(sol: Solicitudes) -> str:
    if not sol.por_operacion:
        return _vacio("El log del emulador no tiene solicitudes a S3. Sube un archivo desde la web y vuelve a generar el informe.")
    mx = max(n for _, n, _ in sol.por_operacion)
    filas = "".join(
        f'<li><span class="nombre">{esc(op)}</span><span class="pista"><span class="barra" data-g="{g}" tabindex="0" '
        f'style="--w:{n / mx * 100:.1f}" data-tip-v="{solicitudes(n)}" data-tip-l="{esc(op)} · {esc(GRUPOS[g])}" '
        f'data-tip-c="--s{SERIE[g]}"></span></span><span class="valor">{num(n)}</span></li>'
        for op, n, g in sol.por_operacion)
    tabla = _tabla("t-ops", "Solicitudes por operación",
                   [("Operación", False), ("Tipo de cobro", False), ("Solicitudes", True)],
                   [[esc(op), esc(GRUPOS[g]), num(n)] for op, n, g in sol.por_operacion],
                   pie=["Total", "", num(sol.total)], larga=True)
    return (f'<figure><figcaption>Solicitudes a S3 por operación, de la más a la menos frecuente</figcaption>{_leyenda()}'
            f'<ul class="barras">{filas}</ul></figure><details><summary>Ver como tabla</summary>{tabla}</details>')


def _html_linea(linea: tuple[str, int, list[Columna]] | None) -> str:
    if linea is None:
        return _vacio("No hay solicitudes con hora para dibujar. Si leíste un log sin marcas de tiempo, genera el informe sin --logs.")
    nombre, seg, columnas = linea
    techo = _techo(max(c.total for c in columnas))
    con_fecha = columnas[0].inicio.astimezone().date() != columnas[-1].inicio.astimezone().date()
    cols = []
    for c in columnas:
        etiqueta = _hora(c.inicio, seg, con_fecha)
        pilas = "".join(f'<i data-g="{g}" style="--n:{c.cuentas[g]}"></i>' for g in GRUPOS if c.cuentas[g])
        detalle = " · ".join(f"{GRUPOS[g].split(' (')[0]}: {c.cuentas[g]}" for g in GRUPOS if c.cuentas[g]) or "sin solicitudes"
        foco = f' tabindex="0" data-tip-v="{solicitudes(c.total)}" data-tip-l="{esc(etiqueta)} · {esc(detalle)}"' if c.total else ""
        cols.append(f'<div class="col"{foco}><div class="pila" style="--h:{c.total / techo * 100:.1f}">{pilas}</div></div>')
    medio = columnas[len(columnas) // 2].inicio
    tabla = _tabla("t-linea", f"Solicitudes por intervalo de {nombre}",
                   [("Intervalo", False)] + [(GRUPOS[g].split(" (")[0], True) for g in GRUPOS] + [("Total", True)],
                   [[esc(_hora(c.inicio, seg, con_fecha))] + [num(c.cuentas[g]) for g in GRUPOS] + [num(c.total)] for c in columnas],
                   larga=True)
    return (f'<figure><figcaption>Solicitudes por intervalo de {esc(nombre)} (hora local)</figcaption>{_leyenda()}'
            f'<div class="linea"><div class="ejey" aria-hidden="true"><span>0</span><span>{num(techo // 2)}</span><span>{num(techo)}</span></div>'
            f'<div class="plot" role="group" aria-label="Solicitudes por intervalo">{"".join(cols)}</div>'
            f'<div class="ejex" aria-hidden="true"><span>{esc(_hora(columnas[0].inicio, seg, con_fecha))}</span>'
            f'<span>{esc(_hora(medio, seg, con_fecha))}</span><span>{esc(_hora(columnas[-1].inicio, seg, con_fecha))}</span></div></div>'
            f'</figure><details><summary>Ver como tabla</summary>{tabla}</details>')


def _html_costos(t: Tarifas, conceptos: list[Concepto], nota: str) -> str:
    filas = [[esc(c.nombre), esc(cantidad(c)), esc(c.tarifa), esc(usd(c.costo))] for c in conceptos]
    tabla = _tabla(f"t-costo-{t.region}", f"Costo en {t.nombre}",
                   [("Concepto", False), ("Cantidad", True), ("Tarifa", False), ("Costo", True)], filas,
                   pie=["Total", "", "", esc(usd(total(conceptos)))])
    return f'<div data-region="{t.region}"{"" if t.region == REGION_PREDETERMINADA else " hidden"}>{tabla}<p class="nota">{esc(nota)}</p></div>'


def _html_proyeccion(e: Escenario, medio_mb: float | None) -> str:
    t = TARIFAS[REGION_PREDETERMINADA]
    conceptos = {c.clave: c for c in proyectar(t, e)}
    filas = []
    for k, clave in (("alm", "almacenamiento"), ("put", "put_list"), ("get", "get"), ("sal", "salida")):
        c = conceptos[clave]
        filas.append(f'<tr><td data-label="Concepto">{esc(c.nombre)}</td><td class="n" data-label="Cantidad" id="r-{k}-cant"></td>'
                     f'<td data-label="Tarifa" id="r-{k}-tarifa"></td><td class="n" data-label="Costo" id="r-{k}-costo"></td></tr>')
    pista = f"Promedio medido en esta prueba: {num(medio_mb, 3)} MB." if medio_mb is not None else "El bucket está vacío ahora."
    return f"""<div class="proy">
<div class="entradas">
  <label class="campo">Fuentes (archivos en S3)<input id="p-fuentes" type="number" min="0" step="1" value="{e.fuentes}" inputmode="numeric"></label>
  <label class="campo">MB por archivo<input id="p-mb" type="number" min="0" step="any" value="{e.mb_por_archivo:g}" inputmode="decimal"></label>
  <label class="campo">Actualizaciones por fuente al mes<input id="p-act" type="number" min="0" step="1" value="{e.actualizaciones_mes}" inputmode="numeric"></label>
  <label class="casilla"><input id="p-fuera" type="checkbox"{" checked" if e.fuera_de_aws else ""}>La API corre fuera de AWS (por ejemplo Render)</label>
</div>
<p class="nota">{esc(pista)} Cada actualización sube la versión nueva ({PUT_POR_ACTUALIZACION} solicitud PUT) y la lee para cargarla ({GET_POR_ACTUALIZACION} solicitudes GET). Si la API corre fuera de AWS, todo lo que lee sale por internet y se cobra como transferencia (los primeros {SALIDA_GRATIS_GB} GB al mes son gratis).</p>
<div><p class="kpi-etiqueta">Costo estimado por mes en <span id="p-region">{esc(t.nombre)}</span></p><p class="total-mes" id="p-total"></p></div>
<div class="tabla-marco" tabindex="0" role="region" aria-labelledby="t-proy"><table><caption id="t-proy">Escenario mensual</caption>
<thead><tr><th scope="col">Concepto</th><th scope="col" class="n">Cantidad</th><th scope="col">Tarifa</th><th scope="col" class="n">Costo</th></tr></thead>
<tbody>{"".join(filas)}</tbody>
<tfoot><tr><td data-label="Concepto">Total al mes</td><td></td><td></td><td class="n" data-label="Costo" id="r-total"></td></tr></tfoot></table></div>
</div>"""


def _html_objetos(objetos: list[dict], limite: int = 200) -> str:
    if not objetos:
        return _vacio("El bucket está vacío: la plataforma borra el objeto cuando eliminas la fuente, y el emulador no guarda nada al reiniciarse.")
    ordenados = sorted(objetos, key=lambda o: -o["bytes"])[:limite]
    filas = [[f'<span title="{esc(o["clave"])}">{esc(o["clave"])}</span>', tam(o["bytes"]),
              esc(o["modificado"].astimezone().strftime("%d/%m/%Y %H:%M")), esc(o["clase"])]
             for o in ordenados]
    nota = f'<p class="nota">Se muestran los {limite} más grandes de {num(len(objetos))}.</p>' if len(objetos) > limite else ""
    return _tabla("t-objetos", "Objetos del bucket",
                  [("Clave", False), ("Tamaño", True), ("Modificado", False), ("Clase", False)], filas,
                  clase_clave=0, larga=True) + nota


def _html_recursos(recursos: list[dict]) -> str:
    if not recursos:
        return _vacio("No se pudo leer el uso de los contenedores (¿Docker está encendido?).")
    mx = max(r["bytes"] for r in recursos) or 1
    filas = "".join(
        f'<li><span class="nombre">{esc(r["nombre"])}</span><span class="pista"><span class="barra" data-g="memoria" tabindex="0" '
        f'style="--w:{r["bytes"] / mx * 100:.1f}" data-tip-v="{esc(tam(r["bytes"]))}" '
        f'data-tip-l="{esc(r["nombre"])} · memoria · CPU {esc(r["cpu"])}"></span></span>'
        f'<span class="valor">{esc(tam(r["bytes"]))} · CPU {esc(r["cpu"])}</span></li>' for r in recursos)
    return ('<figure><figcaption>Memoria en uso por contenedor en este momento. Es el costo de tu equipo, no de AWS.</figcaption>'
            f'<ul class="barras">{filas}</ul></figure>')


@dataclass
class Informe:
    generado: datetime
    endpoint: str
    bucket: str
    objetos: list[dict]
    solicitudes: Solicitudes
    linea: tuple[str, int, list[Columna]] | None
    recursos: list[dict]
    escenario: Escenario
    avisos: list[str]


def construir_html(inf: Informe) -> str:
    sol = inf.solicitudes
    bytes_total = sum(o["bytes"] for o in inf.objetos)
    medidos = {r: calcular(t, put_list=sol.por_grupo["put_list"], get=sol.por_grupo["get"], gratis=sol.por_grupo["gratis"],
                           gb_almacenados=bytes_total / 1024**3) for r, t in TARIFAS.items()}
    nota_costo = ("Almacenamiento: lo que hay hoy en el bucket, facturado como un mes completo. Solicitudes: las del log del emulador. "
                  "La transferencia de salida no se puede medir en el emulador; mira la proyección.")
    medio_mb = bytes_total / len(inf.objetos) / 1024**2 if inf.objetos else None

    hero = _kpi("Costo de esta prueba si fuera AWS real",
                _por_region({r: esc(usd(total(c))) for r, c in medidos.items()}),
                "Un mes de lo que hay hoy en el bucket más las solicitudes medidas, con las tarifas de "
                + _por_region({r: esc(t.nombre) for r, t in TARIFAS.items()}), "hero")
    errores = f"{num(sol.errores)} con respuesta de error (4xx o 5xx)"
    duracion = ("—", "Sin marcas de tiempo")
    if sol.primero and sol.ultimo:
        con_fecha = sol.primero.astimezone().date() != sol.ultimo.astimezone().date()
        duracion = (_duracion(sol.ultimo - sol.primero), f"de {_hora(sol.primero, 60, con_fecha)} a {_hora(sol.ultimo, 60, con_fecha)}")
    kpis = "".join([
        hero,
        _kpi("Pagado por el emulador", esc(usd(0)), "LocalStack Hobby es gratis para uso no comercial; el emulador no factura"),
        _kpi("Solicitudes a S3", esc(num(sol.total)), esc(errores)),
        _kpi("Objetos en el bucket", esc(num(len(inf.objetos))), esc(tam(bytes_total))),
        _kpi("Duración de la prueba", esc(duracion[0]), esc(duracion[1])),
    ])
    avisos = "".join(f'<div class="tarjeta aviso"><p>{esc(a)}</p></div>' for a in inf.avisos)
    opciones = "".join(f'<option value="{r}"{" selected" if r == REGION_PREDETERMINADA else ""}>{esc(t.nombre)}</option>'
                       for r, t in TARIFAS.items())
    costos = "".join(_html_costos(TARIFAS[r], c, nota_costo) for r, c in medidos.items())
    datos = {
        "tarifas": {r: {"nombre": t.nombre, "almacenamiento_gb_mes": t.almacenamiento_gb_mes, "put_list_por_mil": t.put_list_por_mil,
                        "get_por_mil": t.get_por_mil, "salida_gb": t.salida_gb} for r, t in TARIFAS.items()},
        "salida_gratis_gb": SALIDA_GRATIS_GB, "put_por_actualizacion": PUT_POR_ACTUALIZACION, "get_por_actualizacion": GET_POR_ACTUALIZACION,
    }
    otros = ""
    if sol.otros_servicios:
        otros = " Además hubo llamadas a otros servicios de AWS (" + ", ".join(f"{s}: {n}" for s, n in sorted(sol.otros_servicios.items())) + "); no se cobran aquí."
    cuerpo = f"""
<header class="cabecera">
  <h1>Costo de las pruebas con el S3 simulado</h1>
  <p class="sub">Generado el {esc(inf.generado.astimezone().strftime("%d/%m/%Y %H:%M"))} · bucket {esc(inf.bucket)} en {esc(inf.endpoint)}</p>
</header>
<div class="filtros"><label class="campo">Región de tarifas<select id="region">{opciones}</select></label>
  <p class="nota">Tarifas públicas de AWS S3 Standard, descargadas el {TARIFAS_FECHA}. Sin impuestos ni nivel gratuito de tu cuenta.</p></div>
<noscript><div class="tarjeta aviso"><p>El selector de región y la proyección necesitan JavaScript.</p></div></noscript>
{avisos}
<section class="kpis" aria-label="Resumen">{kpis}</section>
<div class="cuadricula">
  <section class="tarjeta" aria-labelledby="h-ops"><h2 id="h-ops">Qué pidió la plataforma</h2>{_html_operaciones(sol)}</section>
  <section class="tarjeta" aria-labelledby="h-linea"><h2 id="h-linea">Cuándo lo pidió</h2>{_html_linea(inf.linea)}</section>
</div>
<div class="cuadricula">
  <section class="tarjeta" aria-labelledby="h-costo"><h2 id="h-costo">Cuánto costaría esta prueba en AWS</h2>{costos}</section>
  <section class="tarjeta" aria-labelledby="h-proy"><h2 id="h-proy">Proyección mensual</h2>{_html_proyeccion(inf.escenario, medio_mb)}</section>
</div>
<div class="cuadricula">
  <section class="tarjeta" aria-labelledby="h-obj"><h2 id="h-obj">Objetos en el bucket</h2>{_html_objetos(inf.objetos)}</section>
  <section class="tarjeta" aria-labelledby="h-rec"><h2 id="h-rec">Recursos del equipo</h2>{_html_recursos(inf.recursos)}</section>
</div>
<section class="tarjeta" aria-labelledby="h-notas"><h2 id="h-notas">Cómo se calculó</h2>
<ul class="notas">
<li>Las solicitudes son las líneas «AWS s3.Operación» del log del contenedor del emulador desde que se creó. Incluyen la creación del bucket y las consultas manuales, y se pierden si el contenedor se recrea.{esc(otros)}</li>
<li>AWS cobra también las solicitudes que responden con error (por ejemplo, un HeadObject de un objeto que no existe).</li>
<li>El almacenamiento se factura por GB-mes, prorrateado por hora; aquí se toma un mes completo de lo que hay hoy.</li>
<li>Las tarifas son las del primer tramo de volumen. No se incluyen la base de datos ni el servidor de la API, que suelen pesar mucho más que S3.</li>
</ul></section>
<div id="tip" role="tooltip" hidden><strong></strong><p><i></i><span></span></p></div>
"""
    datos_json = json.dumps(datos).replace("<", "\\u003c")  # una clave con </script> no puede cerrar la etiqueta
    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Costo del S3 simulado</title>
<style>{CSS}</style>
</head>
<body>
<main class="pagina">{cuerpo}</main>
<script id="datos" type="application/json">{datos_json}</script>
<script>{JS}</script>
</body>
</html>
"""


# --------------------------------------------------------------------------------------------------
# Programa principal
# --------------------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Informe de uso y costo del S3 simulado (LocalStack), como dashboard HTML.")
    ap.add_argument("--salida", type=Path, default=SALIDA, help="archivo HTML de salida")
    ap.add_argument("--abrir", action="store_true", help="abre el informe en el navegador")
    ap.add_argument("--bucket", default=os.getenv("PLATAFORMA_LANDING_BUCKET", "plataforma-landing"))
    ap.add_argument("--endpoint", default=os.getenv("AWS_ENDPOINT_URL_LOCAL", "http://localhost:4566"),
                    help="URL del emulador visto desde este equipo")
    ap.add_argument("--logs", type=Path, help="lee las solicitudes de este archivo de log en vez de pedirlas a Docker")
    ap.add_argument("--desde", help="solo las solicitudes desde esta hora local, p. ej. 2026-11-17T03:00")
    ap.add_argument("--fuentes", type=int, default=Escenario.fuentes, help="proyección: archivos en S3")
    ap.add_argument("--mb", type=float, default=Escenario.mb_por_archivo, help="proyección: MB por archivo")
    ap.add_argument("--actualizaciones", type=int, default=Escenario.actualizaciones_mes, help="proyección: actualizaciones por fuente al mes")
    ap.add_argument("--en-aws", action="store_true", help="proyección: la API corre dentro de AWS (sin transferencia de salida)")
    a = ap.parse_args(argv)

    avisos: list[str] = []
    try:
        texto = a.logs.read_text(encoding="utf-8", errors="replace") if a.logs else leer_logs_docker()
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        avisos.append(f"No se pudo leer el log del emulador: {e}")
        texto = ""
    eventos = parsear_logs(texto)
    if a.desde:
        desde = datetime.fromisoformat(a.desde).astimezone(UTC)  # sin zona = hora local
        eventos = [e for e in eventos if e.momento and e.momento >= desde]
    if texto and not eventos:
        avisos.append("El log no tiene solicitudes de AWS en el periodo pedido.")
    if eventos and not any(e.momento for e in eventos):
        avisos.append("El log no trae marcas de tiempo, así que no hay línea de tiempo ni duración.")

    try:
        objetos = listar_objetos(a.bucket, a.endpoint)
    except Exception as e:  # noqa: BLE001 - cualquier fallo de red o de credenciales se informa y se sigue
        avisos.append(f"No se pudo leer el bucket {a.bucket} en {a.endpoint}: {type(e).__name__}. ¿Está encendido el emulador (iniciar.bat aws)?")
        objetos = []
    try:
        recursos = leer_recursos()
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, KeyError) as e:
        avisos.append(f"No se pudo leer el uso de los contenedores: {e}")
        recursos = []

    inf = Informe(
        generado=datetime.now(UTC), endpoint=a.endpoint, bucket=a.bucket, objetos=objetos,
        solicitudes=resumir(eventos), linea=linea_de_tiempo(eventos), recursos=recursos,
        escenario=Escenario(a.fuentes, a.mb, a.actualizaciones, not a.en_aws), avisos=avisos,
    )
    a.salida.parent.mkdir(parents=True, exist_ok=True)
    a.salida.write_text(construir_html(inf), encoding="utf-8")

    s = inf.solicitudes
    t = TARIFAS[REGION_PREDETERMINADA]
    medido = total(calcular(t, put_list=s.por_grupo["put_list"], get=s.por_grupo["get"], gratis=s.por_grupo["gratis"],
                            gb_almacenados=sum(o["bytes"] for o in objetos) / 1024**3))
    print(f"Informe: {a.salida}")
    print(f"  {num(s.total)} solicitudes a S3, {num(len(objetos))} objetos en el bucket")
    print(f"  Costo de la prueba en AWS ({t.region}): {usd(medido)}   |   en el emulador: {usd(0)}")
    for aviso in avisos:
        print(f"  AVISO: {aviso}")
    if a.abrir:
        webbrowser.open(a.salida.resolve().as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
