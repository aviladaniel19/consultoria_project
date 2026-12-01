"""Tarifas de S3, cálculo del costo y lectura del log de LocalStack.

Lo comparten el recibo de AWS de la plataforma (`web/recibo.py`) y el informe del script
`analisis/informe_costo_aws.py`, así los dos valoran igual. El emulador no factura nada: esto estima cuánto costaría
lo mismo en AWS real con las tarifas públicas de S3.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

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


def tamano(n: float) -> str:
    """Bytes en B, KB, MB o GB (base 1024), con coma decimal."""
    if n < 1024:
        return f"{num(n)} B"
    for unidad, base in (("KB", 1024), ("MB", 1024**2), ("GB", 1024**3)):
        if n < base * 1024 or unidad == "GB":
            return f"{num(n / base, 1 if n / base >= 10 else 2)} {unidad}"
    return f"{num(n)} B"


def cantidad(c: Concepto) -> str:
    """La cantidad de una línea del recibo con su unidad."""
    if c.unidad == "GB-mes":
        return "< 0,001 GB-mes" if 0 < c.cantidad < 0.001 else f"{num(c.cantidad, 3)} GB-mes"
    if c.unidad == "GB":
        return "< 0,01 GB" if 0 < c.cantidad < 0.01 else f"{num(c.cantidad, 2)} GB"
    return f"{num(c.cantidad)} solicitud" if c.cantidad == 1 else f"{num(c.cantidad)} solicitudes"


def usd_tarifa(v: float) -> str:
    """Una tarifa con todos sus decimales (0,023; 0,0405; 0,00056), no redondeada a centavos."""
    dec = max(2, len(f"{v:.5f}".rstrip("0").split(".")[1]))
    return f"US$ {num(v, dec)}"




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



def total(conceptos: list[Concepto]) -> float:
    return sum(c.costo for c in conceptos)


# --------------------------------------------------------------------------------------------------
# Recibo por sesión del emulador (lo anotado en meta.uso_s3, ver almacen.py)
# --------------------------------------------------------------------------------------------------

HORAS_MES = 730                     # AWS prorratea el almacenamiento por hora sobre un mes de 730 horas
NO_SE_COBRA = ("recibo",)           # orígenes que no entran al recibo: medir no debe cambiar lo medido
CAUSAS_DIFERENCIA = (
    ("El script de arranque del emulador crea el bucket (CreateBucket, HeadBucket): esas solicitudes no son de la "
     "plataforma."),
    ("Otros clientes del emulador (el script analisis/informe_costo_aws.py, awslocal, un navegador de S3) no pasan "
     "por la plataforma."),
    "Un reintento automático de boto3 llega dos veces al emulador y la plataforma lo anota una vez.",
    ("La conciliación lee el log del contenedor actual: si el emulador se recreó, el log de sesiones anteriores ya "
     "no existe."),
    ("Lo que pasó después de la última conciliación, como las lecturas con que el recibo mide el bucket, todavía no "
     "está en el conteo del emulador: vuelve a conciliar."),
)


@dataclass
class Linea:
    """Una fila de detalle del recibo: por fuente o por persona."""
    nombre: str
    solicitudes: int = 0
    subida: int = 0
    bajada: int = 0
    almacenado: int = 0
    costo: float = 0.0
    detalle: str = ""


@dataclass
class Conciliacion:
    operacion: str
    grupo: str
    servicio: int                   # anotadas por la plataforma (todas, también las del recibo)
    emulador: int | None            # vistas en el log del emulador; None si no se ha conciliado


@dataclass
class Recibo:
    sesion: dict
    tarifas: Tarifas
    inicio: datetime
    fin: datetime
    en_curso: bool
    conceptos: list[Concepto]
    total: float
    otras_regiones: list[tuple[Tarifas, float]]
    por_fuente: list[Linea]
    por_persona: list[Linea]
    conciliacion: list[Conciliacion]
    conciliado_en: datetime | None
    no_cobradas: int
    errores: int
    almacenado: int                 # bytes en el bucket al final de la sesión, según lo anotado
    fuera_de_aws: bool

    @property
    def horas(self) -> float:
        return max(0.0, (self.fin - self.inicio).total_seconds() / 3600)

    @property
    def solicitudes(self) -> int:
        return sum(int(c.cantidad) for c in self.conceptos if c.unidad == "solicitudes")

    @property
    def coincide(self) -> bool | None:
        if self.conciliado_en is None:
            return None
        return all(c.emulador == c.servicio for c in self.conciliacion)


def _almacenado_por_clave(usos: list[dict]) -> dict[str, int]:
    """Bytes de cada objeto al final de la sesión, rehaciendo las subidas y los borrados anotados. El emulador sin
    persistencia arranca con el bucket vacío, así que todo lo que hay lo subió la sesión."""
    tamano: dict[str, int] = {}
    multiparte: dict[str, int] = {}
    for u in usos:
        clave, op = u["clave"], u["operacion"]
        if not clave or (u["estado"] or 0) >= 300:
            continue
        if op == "PutObject":
            tamano[clave] = u["bytes_subida"] or 0
        elif op == "CreateMultipartUpload":
            multiparte[clave] = 0
        elif op == "UploadPart":
            multiparte[clave] = multiparte.get(clave, 0) + (u["bytes_subida"] or 0)
        elif op == "CompleteMultipartUpload":
            tamano[clave] = multiparte.pop(clave, 0)
        elif op == "AbortMultipartUpload":
            multiparte.pop(clave, None)
        elif op == "DeleteObject":
            tamano.pop(clave, None)
    return tamano


def _costo_solicitudes(t: Tarifas, put_list: int, get: int) -> float:
    return put_list / 1000 * t.put_list_por_mil + get / 1000 * t.get_por_mil


def _conceptos(t: Tarifas, usos: list[dict], almacenado: int, horas: float, fuera_de_aws: bool) -> list[Concepto]:
    grupos = Counter(clasificar(u["operacion"]) for u in usos)
    bajada = sum(u["bytes_bajada"] or 0 for u in usos) if fuera_de_aws else 0
    return calcular(t, put_list=grupos["put_list"], get=grupos["get"], gratis=grupos["gratis"],
                    gb_almacenados=almacenado / 1024**3 * horas / HORAS_MES, gb_salida=bajada / 1024**3)


def sesiones(conn: Any) -> list[dict]:
    """Las sesiones del emulador, de la más reciente a la más antigua, con su fin (el inicio de la siguiente o la
    última vez que se vio) y cuántas solicitudes entran al recibo."""
    from sqlalchemy import text

    filas = [dict(f) for f in conn.execute(text("""
        SELECT s.id, s.inicio, s.visto_en, s.version, s.endpoint, s.bucket,
               lead(s.inicio) OVER (ORDER BY s.inicio) AS siguiente,
               (SELECT max(momento) FROM meta.uso_s3 u WHERE u.sesion = s.id) AS ultimo_uso,
               (SELECT count(*) FROM meta.uso_s3 u WHERE u.sesion = s.id AND u.origen <> ALL(:nc)) AS solicitudes,
               (SELECT max(leido_en) FROM meta.conciliacion_s3 c WHERE c.sesion = s.id) AS conciliado_en
        FROM meta.sesiones_emulador s
        ORDER BY s.inicio DESC
    """), {"nc": list(NO_SE_COBRA)}).mappings()]
    for f in filas:
        f["en_curso"] = f["siguiente"] is None
        f["fin"] = f["siguiente"] or max(x for x in (f["visto_en"], f["ultimo_uso"]) if x)
    return filas


def recibo(conn: Any, sesion_id: str, region: str = REGION_PREDETERMINADA, fuera_de_aws: bool = True,
           ahora: datetime | None = None) -> Recibo | None:
    """El recibo de una sesión del emulador: conceptos con tarifas, detalle por fuente y por persona, y la
    conciliación con el log del emulador. None si la sesión no existe."""
    from sqlalchemy import text

    from .almacen import fuente_de

    s = next((x for x in sesiones(conn) if x["id"] == sesion_id), None)
    if s is None:
        return None
    t = TARIFAS.get(region, TARIFAS[REGION_PREDETERMINADA])
    fin = (ahora or datetime.now(UTC)) if s["en_curso"] else s["fin"]
    todos = [dict(f) for f in conn.execute(text("""
        SELECT u.momento, u.operacion, u.clave, u.fuente, u.bytes_subida, u.bytes_bajada, u.estado, u.origen,
               u.cuenta_id, c.nombre AS cuenta
        FROM meta.uso_s3 u LEFT JOIN acceso.usuarios c ON c.id = u.cuenta_id
        WHERE u.sesion = :s ORDER BY u.momento, u.id
    """), {"s": sesion_id}).mappings()]
    usos = [u for u in todos if u["origen"] not in NO_SE_COBRA]
    tamanos = _almacenado_por_clave(usos)
    almacenado = sum(tamanos.values())
    horas = max(0.0, (fin - s["inicio"]).total_seconds() / 3600)
    conceptos = _conceptos(t, usos, almacenado, horas, fuera_de_aws)
    otras = [(o, total(_conceptos(o, usos, almacenado, horas, fuera_de_aws)))
             for r, o in TARIFAS.items() if r != t.region]

    # por fuente: sus solicitudes, el almacenamiento de sus archivos y la salida en proporción a lo que se leyó
    salida = next(c.costo for c in conceptos if c.clave == "salida")
    bajada_total = sum(u["bytes_bajada"] or 0 for u in usos) or 1
    sin_archivo = "(sin archivo: operaciones sobre el bucket)"
    fuentes: dict[str, Linea] = {}
    grupos_fuente: dict[str, Counter] = {}
    for u in usos:
        nombre = u["fuente"] or sin_archivo
        linea = fuentes.setdefault(nombre, Linea(nombre))
        linea.solicitudes += 1
        linea.subida += u["bytes_subida"] or 0
        linea.bajada += u["bytes_bajada"] or 0
        grupos_fuente.setdefault(nombre, Counter())[clasificar(u["operacion"])] += 1
    for clave, b in tamanos.items():
        nombre = fuente_de(clave) or sin_archivo          # el mismo criterio con que se anotó
        fuentes.setdefault(nombre, Linea(nombre)).almacenado += b
    for nombre, linea in fuentes.items():
        g = grupos_fuente.get(nombre, Counter())
        linea.costo = (_costo_solicitudes(t, g["put_list"], g["get"])
                       + linea.almacenado / 1024**3 * horas / HORAS_MES * t.almacenamiento_gb_mes
                       + salida * linea.bajada / bajada_total)

    # por persona: quién originó las solicitudes (el almacenamiento no se reparte por persona)
    personas: dict[tuple, Linea] = {}
    grupos_persona: dict[tuple, Counter] = {}
    for u in usos:
        clave = (u["cuenta_id"], u["origen"])
        # sin cuenta, lo que viene de la web, de la API o de una carga que se lanzó desde ellas es el modo local
        nombre = u["cuenta"] or ("Sin cuenta (modo local)" if u["origen"] in ("web", "api", "tarea") else "Sistema")
        linea = personas.setdefault(clave, Linea(nombre, detalle=u["origen"]))
        linea.solicitudes += 1
        grupos_persona.setdefault(clave, Counter())[clasificar(u["operacion"])] += 1
    for clave, linea in personas.items():
        g = grupos_persona[clave]
        linea.costo = _costo_solicitudes(t, g["put_list"], g["get"])

    # conciliación: lo anotado (todo, también las mediciones del recibo) frente al log del emulador
    vistas = {f.operacion: f for f in conn.execute(text(
        "SELECT operacion, n, leido_en FROM meta.conciliacion_s3 WHERE sesion = :s AND servicio = 's3'"),
        {"s": sesion_id})}
    conciliado_en = max((f.leido_en for f in vistas.values()), default=None)
    anotadas = Counter(u["operacion"] for u in todos)
    conciliacion = [Conciliacion(op, clasificar(op), anotadas.get(op, 0),
                                 (vistas[op].n if op in vistas else 0) if conciliado_en else None)
                    for op in sorted(set(anotadas) | set(vistas), key=lambda o: (-anotadas.get(o, 0), o))]

    return Recibo(
        sesion=s, tarifas=t, inicio=s["inicio"], fin=fin, en_curso=s["en_curso"], conceptos=conceptos,
        total=total(conceptos), otras_regiones=otras, por_fuente=sorted(fuentes.values(), key=lambda x: (-x.costo, x.nombre)),
        por_persona=sorted(personas.values(), key=lambda x: -x.solicitudes), conciliacion=conciliacion,
        conciliado_en=conciliado_en, no_cobradas=len(todos) - len(usos),
        errores=sum(1 for u in usos if (u["estado"] or 0) >= 400), almacenado=almacenado, fuera_de_aws=fuera_de_aws)


def conciliar(conn: Any, texto_log: str, sesion_actual: Any | None = None) -> dict[str, int]:
    """Reparte las solicitudes del log del emulador entre las sesiones por hora y guarda los conteos de cada sesión
    que aparece en el log. `sesion_actual` (de /_localstack/info) registra la sesión aunque la plataforma aún no haya
    hecho ninguna solicitud. Devuelve cuántas quedaron en cada sesión y cuántas son anteriores a la primera."""
    from sqlalchemy import text

    if sesion_actual is not None:
        conn.execute(text("""
            INSERT INTO meta.sesiones_emulador (id, inicio, version, endpoint) VALUES (:id, :i, :v, :e)
            ON CONFLICT (id) DO UPDATE SET visto_en = now()
        """), {"id": sesion_actual.id, "i": sesion_actual.inicio, "v": sesion_actual.version,
               "e": sesion_actual.endpoint})
    inicios = [(f.inicio, f.id) for f in conn.execute(text(
        "SELECT id, inicio FROM meta.sesiones_emulador ORDER BY inicio"))]
    por_sesion: dict[str, Counter] = {}
    errores: dict[str, Counter] = {}
    sin_sesion = 0
    for e in parsear_logs(texto_log):
        if e.momento is None:
            continue
        sesion = None
        for inicio, sid in inicios:
            if e.momento >= inicio - timedelta(seconds=5):      # el reloj del log y el del emulador difieren un poco
                sesion = sid
        if sesion is None:
            sin_sesion += 1
            continue
        por_sesion.setdefault(sesion, Counter())[(e.servicio, e.operacion)] += 1
        if e.estado >= 400:
            errores.setdefault(sesion, Counter())[(e.servicio, e.operacion)] += 1
    for sesion, conteo in por_sesion.items():
        conn.execute(text("DELETE FROM meta.conciliacion_s3 WHERE sesion = :s"), {"s": sesion})
        for (servicio, op), n in conteo.items():
            conn.execute(text("""
                INSERT INTO meta.conciliacion_s3 (sesion, servicio, operacion, n, errores)
                VALUES (:s, :sv, :op, :n, :e)
            """), {"s": sesion, "sv": servicio, "op": op, "n": n,
                   "e": errores.get(sesion, Counter())[(servicio, op)]})
    return {"sin_sesion": sin_sesion} | {s: sum(c.values()) for s, c in por_sesion.items()}
