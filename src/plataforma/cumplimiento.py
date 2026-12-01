"""Capa legal: qué textos rigen el servicio, quién los aceptó y si lo que el servicio hace coincide con lo que dice.

Tres piezas, para que los textos legales no se desfasen del código:

- **Documentos versionados.** Cada texto (Términos, Política de Privacidad, Política de Cookies) tiene una versión y la
  huella SHA-256 de su plantilla. Si alguien edita el texto sin subir la versión, `tests/test_cumplimiento.py` falla:
  así nadie queda aceptando un texto distinto del que se le mostró.
- **Prueba de la autorización.** `registrar` guarda en `meta.aceptaciones` (solo inserciones) qué versión aceptó o revocó
  cada sujeto. El sujeto es el número de la cuenta («u12»), nunca su correo. No se guarda la IP ni el navegador.
- **Inventarios.** Qué cookies y almacenamiento usa la web, qué formularios piden datos personales y qué terceros reciben
  datos. Las páginas legales se dibujan desde aquí, y `verificar` compara el inventario con el código real (plantillas,
  JavaScript, cookies que se envían): si alguien agrega una cookie analítica o un campo personal sin declararlo, se nota.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from importlib.resources import files
from importlib.resources.abc import Traversable
from types import SimpleNamespace
from typing import Literal
from urllib.parse import urlsplit

from sqlalchemy import Connection, text

from .config import acceso_abierto, get_settings

COOKIE_SESION = "pd_sesion"         # código aleatorio de la sesión; la base guarda solo su huella
COOKIES_RETIRADAS = ("pd_clave", "pd_acepto")   # del modo de claves compartidas: se borran al salir
SESION_DIAS = 30                    # lo citan los textos legales vigentes; la sesión real dura sesion_horas
PRUEBAS_ANIOS = 5                   # cuánto se conserva el registro de aceptaciones (ver docs/cumplimiento-legal.md)
NO_DEFINIDO = "[por definir]"


# ============================================================================ documentos
@dataclass(frozen=True)
class Documento:
    clave: str
    titulo: str
    version: str          # fecha de publicación; sube con cada cambio del texto
    sha256: str           # huella de la plantilla de esa versión
    plantilla: str
    ruta: str
    cambios: str          # qué cambió respecto de la versión anterior, para la pantalla de nueva aceptación
    se_acepta: bool = True


DOCUMENTOS: dict[str, Documento] = {d.clave: d for d in (
    Documento("terminos", "Términos y Condiciones de Uso", "2026-11-26",
              "9430fa196b043b9e7881548ce424938c4162cfb6765f6aa4e06c95d312abb5de",
              "legal_terminos.html", "/terminos", "Primera versión publicada."),
    Documento("privacidad", "Política de Tratamiento de Datos Personales y Privacidad", "2026-11-26",
              "116ad495cedca6502dc50ce33e1d25a75ed696a0fa0c151f341b7238446023c8",
              "legal_privacidad.html", "/privacidad", "Primera versión publicada."),
    Documento("cookies", "Política de Cookies y Almacenamiento Local", "2026-11-26",
              "7b9cd1c600bbd5d28b15a8261ef59c842973b40b2cab03e39ce47a3eb6ac9cbd",
              "legal_cookies.html", "/cookies", "Primera versión publicada.", se_acepta=False),
)}


def aceptables() -> list[Documento]:
    """Los textos que la persona debe aceptar: la Política de Cookies solo informa."""
    return [d for d in DOCUMENTOS.values() if d.se_acepta]


def _web() -> Traversable:
    return files("plataforma.web")


def texto_fuente(doc: Documento) -> str:
    """Plantilla del documento con saltos de línea normalizados: la huella es igual en Windows y en Linux."""
    return _web().joinpath("templates", doc.plantilla).read_text(encoding="utf-8").replace("\r\n", "\n")


def huella_texto(doc: Documento) -> str:
    return hashlib.sha256(texto_fuente(doc).encode("utf-8")).hexdigest()


# ========================================================================== responsable
@dataclass(frozen=True)
class Responsable:
    nombre: str
    area: str
    nit: str
    direccion: str
    correo: str
    telefono: str

    @property
    def faltantes(self) -> list[str]:
        """Datos que la Política debe traer (Decreto 1074 de 2015, cap. 25 (políticas de tratamiento)) y no están configurados."""
        pedidos = {"nombre": "PLATAFORMA_LEGAL_RESPONSABLE", "direccion": "PLATAFORMA_LEGAL_DIRECCION",
                   "correo": "PLATAFORMA_LEGAL_CORREO", "telefono": "PLATAFORMA_LEGAL_TELEFONO"}
        return [var for campo, var in pedidos.items() if not getattr(self, campo)]


def responsable() -> Responsable:
    s = get_settings()
    return Responsable(s.legal_responsable.strip(), s.legal_area.strip(), s.legal_nit.strip(),
                       s.legal_direccion.strip(), s.legal_correo.strip(), s.legal_telefono.strip())


# ================================================================== inventario: almacenamiento
@dataclass(frozen=True)
class Almacenamiento:
    nombre: str
    tipo: Literal["cookie", "localStorage"]
    categoria: Literal["necesaria", "preferencia", "analitica", "publicidad", "seguimiento"]
    finalidad: str
    contenido: str
    duracion: str
    proveedor: str
    cuando: str
    personal: bool = False

    @property
    def requiere_consentimiento(self) -> bool:
        """Necesarias y preferencias pedidas por la persona, sin datos personales, no lo requieren. Todo lo demás sí."""
        return self.categoria in ("analitica", "publicidad", "seguimiento") or (
            self.personal and self.categoria != "necesaria")


ALMACENAMIENTO: tuple[Almacenamiento, ...] = (
    Almacenamiento(
        COOKIE_SESION, "cookie", "necesaria",
        "Mantener abierta tu sesión: sin ella habría que escribir el correo y la contraseña en cada página.",
        "Un código aleatorio que identifica tu sesión. No contiene tu correo ni tu contraseña; la plataforma guarda "
        "solo una huella del código, así que ni quien lea la base de datos puede usarlo.",
        f"Hasta {get_settings().sesion_horas} horas; se cierra antes tras "
        f"{get_settings().sesion_inactividad_min} minutos sin uso, o cuando cierras sesión",
        "Esta plataforma (propia, no de terceros)", "Al ingresar con tu correo y tu contraseña", personal=True),
    Almacenamiento(
        "tema", "localStorage", "preferencia",
        "Recordar si prefieres el tema claro o el oscuro.", "La palabra «light» o «dark». Nunca sale de tu navegador.",
        "Hasta que lo borres tú o vuelvas a elegir el tema del sistema", "Esta plataforma (propia, no de terceros)",
        "Solo si pulsas el botón de tema, o abres un enlace con ?tema=oscuro|claro"),
)


# ===================================================================== inventario: formularios
@dataclass(frozen=True)
class Formulario:
    plantilla: str
    accion: str                      # ruta, con * en lugar de las expresiones {{ … }}
    descripcion: str
    personales: tuple[str, ...] = ()  # campos con datos de quien escribe
    casillas: bool = False            # lleva las dos casillas independientes
    condicion: str = ""               # campo que vuelve obligatorias las casillas (vacío: siempre)
    sin_casillas: str = ""            # por qué un formulario con datos personales no lleva casillas
    terceros: bool = False            # lo que se carga puede traer datos personales de otras personas


FORMULARIOS: tuple[Formulario, ...] = (
    Formulario("ingresar.html", "/ingresar", "Ingreso con correo y contraseña", ("correo", "clave"),
               sin_casillas="Solo comprueba la cuenta. La autorización se dio al solicitarla, y si cambia una versión "
                            "de los textos la plataforma pide aceptarla de nuevo en /aceptar antes de seguir."),
    Formulario("registro.html", "/registro", "Solicitud de una cuenta", ("nombre", "correo", "clave"), casillas=True),
    Formulario("restablecer.html", "/restablecer/*", "Contraseña nueva con un enlace de un solo uso", ("clave",),
               sin_casillas="Cambia la contraseña de una cuenta que ya aceptó los textos; no recoge datos nuevos."),
    Formulario("cuenta.html", "/cuenta/clave", "Cambio de contraseña", ("clave",),
               sin_casillas="Cambia la contraseña de una cuenta que ya aceptó los textos; no recoge datos nuevos."),
    Formulario("cuenta.html", "/cuenta/claves-api", "Crear una clave personal de la API"),
    Formulario("cuenta.html", "/cuenta/claves-api/*/revocar", "Revocar una clave de la API"),
    Formulario("cuenta.html", "/cuenta/sesiones/cerrar", "Cerrar las demás sesiones"),
    Formulario("usuarios.html", "/usuarios/aprobar", "Aprobar o rechazar solicitudes de cuenta"),
    Formulario("usuarios.html", "/usuarios/*", "Cambiar el rol, los permisos o el estado de una cuenta"),
    Formulario("aceptar.html", "/aceptar", "Nueva aceptación cuando cambia una versión", casillas=True),
    Formulario("legal_privacidad.html", "/privacidad/revocar", "Revocar la autorización: no pide ningún dato"),
    Formulario("_pestana_bitacora.html", "/datos/*/*/bitacora", "Nota nueva en la bitácora, a nombre de la cuenta",
               casillas=True),
    Formulario("_nota_editar.html", "/bitacora/nota/*", "Edición de una nota de la bitácora, a nombre de la cuenta",
               casillas=True),
    Formulario("revisar.html", "/cargar/publicar/*", "Publicar un dataset, con correo de contacto opcional",
               ("correo",), casillas=True, condicion="correo"),
    Formulario("editar.html", "/fuentes/*/gobernanza", "Responsable y custodio del dato",
               ("owner", "steward"),
               sin_casillas="Son datos de cargos y dependencias, no de quien escribe: el formulario pide registrar "
                            "la dependencia o el cargo, y un nombre propio solo con conocimiento de la persona."),
    Formulario("cargar.html", "/cargar/archivo", "Subir un archivo", terceros=True),
    Formulario("cargar.html", "/cargar/api", "Conectar una API", terceros=True),
    Formulario("editar.html", "/fuentes/*/columnas", "Columnas del dataset"),
    Formulario("editar.html", "/fuentes/*/registros/archivo", "Agregar registros desde un archivo", terceros=True),
    Formulario("editar.html", "/fuentes/*/registros/mas", "Traer más registros de la API"),
    Formulario("editar.html", "/fuentes/*/complementar", "Agregar columnas desde un archivo", terceros=True),
    Formulario("filas.html", "/fuentes/*/filas", "Escribir una fila a mano", terceros=True),
    Formulario("ficha.html", "/fuentes/*/actualizar", "Actualizar una fuente"),
    Formulario("salud.html", "/fuentes/*/actualizar", "Actualizar una fuente"),
    Formulario("salud.html", "/fuentes/*/archivo", "Reemplazar el archivo de una fuente", terceros=True),
    Formulario("eliminar.html", "/fuentes/*/eliminar", "Eliminar una fuente"),
)
CAMPO_PERSONAL = re.compile(r"(?<![a-z])(cedula|documento|telefono|celular|direccion|nacimiento|genero|edad|nombre|"
                            r"correo|email|autor|owner|steward|responsable|clave|password)(?![a-z])", re.IGNORECASE)


# ============================================================================ inventario: terceros
@dataclass(frozen=True)
class Tercero:
    nombre: str
    rol: str
    recibe: str
    ubicacion: str
    cuando: str
    dominios: tuple[str, ...] = ()


TERCEROS: tuple[Tercero, ...] = (
    Tercero("Proveedor de alojamiento y de base de datos (por ejemplo, Render)", "Encargado del tratamiento",
            "Todo lo que guarda la plataforma: catálogo, bitácora, registro de aceptaciones, archivos y los registros "
            "de acceso del servidor (dirección IP y direcciones visitadas).",
            "Fuera de Colombia, según la región que se contrate", "Siempre que la plataforma se despliega en la nube"),
    Tercero("Amazon Web Services (S3)", "Encargado del tratamiento",
            "Los archivos que se suben para crear datasets.", "Fuera de Colombia, según la región del bucket",
            "Solo si se configura PLATAFORMA_LANDING_BUCKET"),
    Tercero("jsDelivr (cdn.jsdelivr.net) y fastapi.tiangolo.com", "Tercero que sirve archivos",
            "Tu dirección IP y los datos de tu navegador, al abrir la página /docs (documentación interactiva de la API). "
            "Ninguna otra página de la plataforma carga recursos externos.",
            "Red de distribución de contenido, fuera de Colombia", "Solo al abrir /docs",
            ("cdn.jsdelivr.net", "fastapi.tiangolo.com")),
)


# ============================================================================= registro en la base
def asegurar_documentos(conn: Connection) -> None:
    """Guarda una copia del texto de cada versión vigente la primera vez que alguien la acepta."""
    for d in aceptables():
        conn.execute(text("""
            INSERT INTO meta.documentos_legales (documento, version, sha256, texto)
            VALUES (:d, :v, :h, :t) ON CONFLICT (documento, version) DO NOTHING
        """), {"d": d.clave, "v": d.version, "h": huella_texto(d), "t": texto_fuente(d)})


def registrar(conn: Connection, sujeto: str, contexto: str, accion: Literal["aceptar", "revocar"] = "aceptar") -> None:
    """Deja constancia de que `sujeto` aceptó (o revocó) las versiones vigentes. Quien llama hace el commit."""
    asegurar_documentos(conn)
    for d in aceptables():
        conn.execute(text("""
            INSERT INTO meta.aceptaciones (sujeto, documento, version, accion, contexto)
            VALUES (:s, :d, :v, :a, :c)
        """), {"s": sujeto, "d": d.clave, "v": d.version, "a": accion, "c": contexto})


def estado(conn: Connection, sujeto: str) -> dict[str, dict[str, str]]:
    """Última acción de `sujeto` sobre cada documento: {documento: {version, accion, cuando}}."""
    filas = conn.execute(text("""
        SELECT DISTINCT ON (documento) documento, version, accion, registrada_en::text AS cuando
        FROM meta.aceptaciones WHERE sujeto = :s ORDER BY documento, id DESC
    """), {"s": sujeto}).mappings()
    return {f["documento"]: {"version": f["version"], "accion": f["accion"], "cuando": f["cuando"]} for f in filas}


def acepto_en_base(conn: Connection, sujeto: str) -> bool:
    e = estado(conn, sujeto)
    return all(e.get(d.clave, {}).get("accion") == "aceptar" and e[d.clave]["version"] == d.version
               for d in aceptables())


def contexto() -> SimpleNamespace:
    """Lo que las plantillas legales necesitan: se pide al dibujar la página, así toma la configuración vigente."""
    r = responsable()
    return SimpleNamespace(
        responsable=r, documentos=DOCUMENTOS, terminos=DOCUMENTOS["terminos"], privacidad=DOCUMENTOS["privacidad"],
        cookies=DOCUMENTOS["cookies"], almacenamiento=ALMACENAMIENTO, terceros=TERCEROS, sesion_dias=SESION_DIAS,
        pruebas_anios=PRUEBAS_ANIOS, no_definido=NO_DEFINIDO, hay_ingreso=not acceso_abierto())


# ================================================================================ exploración
_RECURSO_EXTERNO = re.compile(
    r"""(?:\bsrc|\bhref|\bhx-(?:get|post)|\baction)\s*=\s*["'](https?://[^"']+)"""
    r"""|url\(\s*["']?(https?://[^)"']+)|@import\s+["'](https?://[^"']+)|fetch\(\s*["'](https?://[^"']+)""", re.IGNORECASE)
_RASTREADORES = re.compile(r"google-analytics|googletagmanager|gtag\(|fbq\(|facebook\.net|hotjar|clarity\.ms|"
                           r"segment\.(?:com|io)|mixpanel|amplitude\.com|doubleclick|matomo|plausible\.io|posthog|"
                           r"_paq\.push|adsbygoogle|sentry\.io", re.IGNORECASE)
_USO_ALMACENAMIENTO = re.compile(r"sessionStorage|document\.cookie|indexedDB|caches\.open|localStorage\.setItem\(\s*"
                                 r"(?P<comilla>[\"'])(?P<clave>[^\"']+)(?P=comilla)")
_FORM = re.compile(r"<form\b(?P<attrs>[^>]*)>(?P<cuerpo>.*?)</form>", re.DOTALL | re.IGNORECASE)
_CAMPO = re.compile(r"<(?:input|select|textarea)\b[^>]*?\bname=\"([^\"]+)\"", re.DOTALL | re.IGNORECASE)
_ACCION = re.compile(r"""(?:\baction|\bhx-post)\s*=\s*["']([^"']+)""", re.IGNORECASE)


def _archivos_web(*carpetas: str, sufijos: tuple[str, ...]) -> dict[str, str]:
    """{ruta relativa: texto} de los archivos propios de la web (sin lo vendido por terceros, como htmx)."""
    salida: dict[str, str] = {}
    raiz = _web()
    for carpeta in carpetas:
        base = raiz.joinpath(carpeta)
        if not base.is_dir():
            continue
        for f in base.iterdir():
            if f.is_file() and f.name.endswith(sufijos):
                salida[f"{carpeta}/{f.name}"] = f.read_text(encoding="utf-8")
    return salida


def _normalizar(accion: str) -> str:
    return re.sub(r"\{\{.*?\}\}", "*", accion).split("?")[0]


def formularios_en_plantillas() -> list[dict[str, object]]:
    """Cada formulario que envía datos (POST o HTMX), con sus campos y si trae las casillas de aceptación."""
    hallados: list[dict[str, object]] = []
    for ruta, fuente in _archivos_web("templates", sufijos=(".html",)).items():
        for m in _FORM.finditer(fuente):
            attrs, cuerpo = m["attrs"], m["cuerpo"]
            accion = _ACCION.search(attrs)
            if not accion or not (re.search(r"""method\s*=\s*["']post["']""", attrs, re.IGNORECASE) or "hx-post" in attrs):
                continue
            hallados.append({"plantilla": ruta.split("/", 1)[1], "accion": _normalizar(accion[1]),
                             "campos": set(_CAMPO.findall(cuerpo)), "casillas": "casillas_consentimiento(" in cuerpo})
    return hallados


# ================================================================================= verificación
@dataclass(frozen=True)
class Hallazgo:
    codigo: str
    nivel: Literal["ok", "aviso", "error", "manual"]
    titulo: str
    detalle: str = ""
    norma: str = field(default="", compare=False)


def _ok(codigo: str, titulo: str, norma: str = "") -> Hallazgo:
    return Hallazgo(codigo, "ok", titulo, norma=norma)


def verificar(conn: Connection | None = None) -> list[Hallazgo]:
    """Compara lo que dicen los textos legales con lo que hace el código. Los de nivel «manual» no se pueden
    comprobar con software: los decide una persona (Oficina Jurídica, oficial de protección de datos)."""
    h: list[Hallazgo] = []
    h += _verificar_responsable()
    h += _verificar_documentos(conn)
    h += _verificar_almacenamiento()
    h += _verificar_terceros()
    h += _verificar_formularios()
    h += _verificar_acceso()
    h += _pendientes_manuales()
    return h


def _verificar_responsable() -> list[Hallazgo]:
    norma = "Ley 1581 de 2012, art. 17 y 12; Decreto 1074 de 2015, cap. 25 (políticas de tratamiento)"
    faltan = responsable().faltantes
    if faltan:
        return [Hallazgo("responsable", "error", "Faltan datos del responsable del tratamiento",
                         "Define " + ", ".join(faltan) + ". Sin ellos las políticas dicen «" + NO_DEFINIDO
                         + "» donde deben ir el domicilio y los canales de consultas y reclamos.", norma)]
    return [_ok("responsable", "El responsable y sus canales de consultas y reclamos están definidos", norma)]


def _verificar_documentos(conn: Connection | None) -> list[Hallazgo]:
    norma = "Decreto 1074 de 2015, cap. 25 (prueba de la autorización)"
    desfasados = [f"{d.clave} (versión {d.version})" for d in DOCUMENTOS.values() if huella_texto(d) != d.sha256]
    if desfasados:
        return [Hallazgo("documentos", "error", "Un texto legal cambió sin subir su versión",
                         "Sube la versión y la huella de: " + ", ".join(desfasados) + ".", norma)]
    h = [_ok("documentos", "Cada texto legal tiene una versión y una huella que coincide con su contenido", norma)]
    if conn is None:
        return h
    guardadas = {(f.documento, f.version): f.sha256 for f in conn.execute(text(
        "SELECT documento, version, sha256 FROM meta.documentos_legales")).mappings().all()}
    distintas = [d.clave for d in aceptables() if guardadas.get((d.clave, d.version), d.sha256) != d.sha256]
    if distintas:
        h.append(Hallazgo("aceptaciones", "error", "El texto guardado de una versión no es el de hoy",
                          "Alguien aceptó un texto distinto del que se muestra: " + ", ".join(distintas) + ".", norma))
    else:
        n = conn.execute(text("SELECT count(DISTINCT sujeto) FROM meta.aceptaciones")).scalar_one()
        h.append(_ok("aceptaciones", f"El registro de aceptaciones es coherente ({n} sujetos con aceptación)", norma))
    return h


def _verificar_almacenamiento() -> list[Hallazgo]:
    norma = "Ley 1581 de 2012, art. 9 (autorización); doctrina de la SIC sobre cookies"
    declaradas = {a.nombre for a in ALMACENAMIENTO if a.tipo == "localStorage"}
    problemas: list[str] = []
    for ruta, fuente in _archivos_web("templates", "static/js", sufijos=(".html", ".js")).items():
        for m in _USO_ALMACENAMIENTO.finditer(fuente):
            if m["clave"] is None or m["clave"] not in declaradas:
                problemas.append(f"{ruta}: {m[0].strip()[:50]}")
        if _RASTREADORES.search(fuente):
            problemas.append(f"{ruta}: parece un rastreador o una herramienta de analítica")
    for ruta in _python_que_fija_cookies():
        problemas.append(f"{ruta}: fija cookies fuera de web/consentimiento.py")
    h: list[Hallazgo] = []
    if problemas:
        h.append(Hallazgo("almacenamiento", "error", "Hay almacenamiento o rastreo que no está en el inventario",
                          "; ".join(problemas), norma))
    else:
        h.append(_ok("almacenamiento", "Todo el almacenamiento del navegador está en el inventario", norma))
    pide = [a.nombre for a in ALMACENAMIENTO if a.requiere_consentimiento]
    if pide:
        h.append(Hallazgo("consentimiento_cookies", "error", "Hay cookies que exigen consentimiento y no hay mecanismo",
                          "Agrega un banner con aceptar, rechazar y configurar antes de usar: " + ", ".join(pide), norma))
    else:
        h.append(_ok("consentimiento_cookies", "Ninguna cookie exige consentimiento previo: no corresponde un banner",
                     norma))
    return h


def _python_que_fija_cookies() -> list[str]:
    raiz = files("plataforma")
    fuera: list[str] = []

    def recorrer(carpeta: Traversable, prefijo: str) -> None:
        for f in carpeta.iterdir():
            if f.is_dir() and f.name not in ("static", "__pycache__"):
                recorrer(f, f"{prefijo}{f.name}/")
            elif (f.name.endswith(".py") and f"{prefijo}{f.name}" != "web/consentimiento.py"
                  and re.search(r"\.set_cookie\(", f.read_text(encoding="utf-8"))):
                fuera.append(f"{prefijo}{f.name}")

    recorrer(raiz, "")
    return fuera


def _verificar_terceros() -> list[Hallazgo]:
    norma = "Ley 1581 de 2012, art. 26 (transferencia) y Decreto 1074 de 2015, cap. 25 (transmisión)"
    permitidos = {d for t in TERCEROS for d in t.dominios}
    externos: list[str] = []
    for ruta, fuente in _archivos_web("templates", "static/js", "static/css", sufijos=(".html", ".js", ".css")).items():
        for m in _RECURSO_EXTERNO.finditer(fuente):
            host = urlsplit(next(g for g in m.groups() if g)).hostname or ""
            if host not in permitidos:
                externos.append(f"{ruta}: {host}")
    h: list[Hallazgo] = []
    if externos:
        h.append(Hallazgo("recursos_externos", "error", "Una página carga recursos de un tercero no declarado",
                          "; ".join(externos) + ". Decláralo en TERCEROS y en la Política, o sírvelo desde la plataforma.",
                          norma))
    else:
        h.append(_ok("recursos_externos", "Las páginas de la plataforma no cargan recursos de terceros", norma))
    h.append(Hallazgo("docs_cdn", "aviso", "/docs carga archivos desde jsDelivr y fastapi.tiangolo.com",
                      "La IP de quien abre /docs llega a esos proveedores. Está declarado en la Política; para evitarlo, "
                      "sirve Swagger UI desde /static (FastAPI: swagger_js_url y swagger_css_url).", norma))
    return h


def _verificar_formularios() -> list[Hallazgo]:
    norma = "Ley 1581 de 2012, arts. 9 y 12; Decreto 1074 de 2015, cap. 25 (modo de obtener la autorización)"
    reales = formularios_en_plantillas()
    por_clave = {(f["plantilla"], f["accion"]): f for f in reales}
    declarados = {(f.plantilla, f.accion): f for f in FORMULARIOS}
    problemas: list[str] = []
    problemas += [f"{p} {a}: formulario sin clasificar" for (p, a) in por_clave if (p, a) not in declarados]
    problemas += [f"{p} {a}: está en el inventario y no en las plantillas" for (p, a) in declarados
                  if (p, a) not in por_clave]
    templates = _archivos_web("templates", sufijos=(".html",))
    for clave, decl in declarados.items():
        real = por_clave.get(clave)
        if real is None:
            continue
        campos = real["campos"]
        problemas += [f"{clave[0]} {clave[1]}: declara el campo «{c}» y no existe" for c in decl.personales
                      if c not in campos]
        problemas += [f"{clave[0]} {clave[1]}: el campo «{c}» parece un dato personal y no está declarado"
                      for c in sorted(campos) if CAMPO_PERSONAL.search(c)
                      and c not in decl.personales and not c.startswith("acepto_")]
        if decl.casillas and not real["casillas"]:
            problemas.append(f"{clave[0]} {clave[1]}: debe llevar las dos casillas y no las lleva")
        if decl.personales and not decl.casillas and not decl.sin_casillas:
            problemas.append(f"{clave[0]} {clave[1]}: pide datos personales sin casillas ni justificación")
        if decl.terceros and "_aviso_terceros.html" not in templates.get(f"templates/{clave[0]}", ""):
            problemas.append(f"{clave[0]} {clave[1]}: carga datos y no muestra el aviso sobre datos de terceros")
    if problemas:
        return [Hallazgo("formularios", "error", "Hay formularios que no cumplen lo declarado",
                         "; ".join(problemas), norma)]
    con = sum(f.casillas for f in FORMULARIOS)
    return [_ok("formularios", f"{len(reales)} formularios clasificados; {con} llevan las dos casillas de aceptación",
                norma)]


def _verificar_acceso() -> list[Hallazgo]:
    if acceso_abierto():
        return [Hallazgo("acceso", "aviso", "Modo local sin ingreso",
                         "No se pide aceptación al entrar porque no hay ingreso. Es lo esperado en un equipo propio; "
                         "no lo uses para publicar la plataforma en una red.")]
    return [_ok("acceso", "El ingreso exige aceptar los Términos y la Política de Privacidad")]


def _pendientes_manuales() -> list[Hallazgo]:
    return [
        Hallazgo("juridica", "manual", "Revisión jurídica de los textos",
                 "La Oficina Jurídica o el oficial de protección de datos de la Universidad debe revisar y aprobar los "
                 f"textos antes de publicar (versión {DOCUMENTOS['terminos'].version}).", "Ley 1581 de 2012"),
        Hallazgo("rnbd", "manual", "Inscripción en el Registro Nacional de Bases de Datos",
                 "Verifica si la Universidad debe inscribir esta base de datos (obligatorio para entidades sin ánimo de "
                 "lucro con activos totales superiores a 100.000 UVT).", "Ley 1581 de 2012, art. 25; Decreto 090 de 2018"),
        Hallazgo("transmision", "manual", "Contrato o autorización para la transmisión internacional",
                 "El proveedor de alojamiento y el almacenamiento S3 están fuera de Colombia: documenta el contrato de "
                 "transmisión o confirma que la autorización cubre el envío.", "Decreto 1074 de 2015, cap. 25 (transmisiones internacionales)"),
        Hallazgo("licencia", "manual", "Licencia del software",
                 "Los Términos remiten a la licencia del repositorio y el README la deja pendiente.", ""),
    ]
