"""Cuentas, roles, sesiones y claves personales de la API.

Tres roles: usuario final, administrador y superadministrador. «Docente» no es un rol: es un permiso que un administrador
le da a un usuario final y que le deja aprobar estudiantes y darles el permiso «api». Una sola función decide qué puede
hacer cada quien (`puede`), y la usan la web, la API y la línea de comandos.

Lo que se guarda:
- Contraseñas con scrypt (biblioteca estándar), con sus parámetros en la misma huella para poder subirlos después.
- Códigos de sesión, de enlaces y claves de API solo como huella SHA-256: tienen 32 bytes aleatorios, así que no hace
  falta un cálculo lento. Quien lea la base no puede usarlos.
- La auditoría guarda quién hizo qué y sobre quién, sin secretos.

Las funciones reciben una conexión y no hacen commit: quien llama decide la transacción.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, text

from .config import get_settings, split_csv

ROLES = ("usuario", "admin", "superadmin")
NIVEL = {"usuario": 0, "admin": 1, "superadmin": 2}
NOMBRE_ROL = {"usuario": "Usuario final", "admin": "Administrador", "superadmin": "Superadministrador"}
VINCULOS = {"estudiante": "Estudiante", "docente": "Docente", "otro": "Otro"}
PERMISOS = {"docente": "Docente", "api": "API"}
ESTADOS = {"pendiente": "Pendiente", "activa": "Activa", "desactivada": "Desactivada", "rechazada": "Rechazada"}

CLAVE_MIN, CLAVE_MAX = 12, 128
MAX_INTENTOS, BLOQUEO_MIN = 10, 15                 # por cuenta, además del límite por IP
ENLACE_HORAS = 24
CLAVES_API_MAX, CLAVE_API_DIAS, CLAVE_API_DIAS_MAX = 5, 120, 365
RECHAZADAS_DIAS = 30                               # las solicitudes rechazadas se borran después
SCRYPT = (15, 8, 3)                                # log2(N), r, p: unos 32 MiB por verificación
CORREO = re.compile(r"^[^@\s]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
CLAVE_API = re.compile(r"^pd_([0-9a-f]{8})_[A-Za-z0-9_-]{20,64}$")


class ErrorCuenta(Exception):
    """Algo que la persona puede corregir: el mensaje se le muestra tal cual."""


class NoPermitido(ErrorCuenta):
    pass


@dataclass(frozen=True)
class Usuario:
    id: int
    correo: str
    nombre: str
    rol: str
    vinculo: str
    estado: str
    curso: str | None = None
    permisos: frozenset[str] = field(default_factory=frozenset)
    aprobada_por: int | None = None
    creada_en: Any = None
    aprobada_en: Any = None
    ultimo_ingreso: Any = None

    @property
    def nivel(self) -> int:
        return NIVEL[self.rol]

    @property
    def es_admin(self) -> bool:
        return self.nivel >= 1

    @property
    def es_super(self) -> bool:
        return self.rol == "superadmin"

    @property
    def es_docente(self) -> bool:
        """Usuario final con el permiso especial de docente."""
        return self.rol == "usuario" and "docente" in self.permisos

    @property
    def usa_api(self) -> bool:
        return self.es_admin or self.es_docente or "api" in self.permisos

    @property
    def sujeto(self) -> str:
        """Cómo se identifica en el registro de aceptaciones de los textos legales."""
        return "local" if self.id == 0 else f"u{self.id}"

    @property
    def etiqueta_rol(self) -> str:
        return "Docente" if self.es_docente else NOMBRE_ROL[self.rol]


# Quien usa la plataforma en modo abierto_local: sin cuentas, con todos los permisos, solo en este equipo.
LOCAL = Usuario(id=0, correo="local", nombre="Este equipo (modo local)", rol="superadmin", vinculo="otro",
                estado="activa")

_COLUMNAS = ("id, correo, nombre, rol, vinculo, estado, curso, permisos, aprobada_por, creada_en, aprobada_en, "
             "ultimo_ingreso")


def _usuario(fila: Any) -> Usuario:
    m = dict(fila._mapping) if hasattr(fila, "_mapping") else dict(fila)
    return Usuario(id=m["id"], correo=m["correo"], nombre=m["nombre"], rol=m["rol"], vinculo=m["vinculo"],
                   estado=m["estado"], curso=m["curso"], permisos=frozenset(m["permisos"] or ()),
                   aprobada_por=m["aprobada_por"], creada_en=m["creada_en"], aprobada_en=m["aprobada_en"],
                   ultimo_ingreso=m["ultimo_ingreso"])


# ================================================================================ contraseñas
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _desde_b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _scrypt(clave: str, sal: bytes, ln: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(clave.encode("utf-8"), salt=sal, n=2 ** ln, r=r, p=p, dklen=32,
                          maxmem=256 * 2 ** ln * r * p + 2 ** 20)


def huella_clave(clave: str) -> str:
    ln, r, p = SCRYPT
    sal = os.urandom(16)
    return f"scrypt${ln}${r}${p}${_b64(sal)}${_b64(_scrypt(clave, sal, ln, r, p))}"


def verificar_clave(clave: str, huella: str) -> bool:
    try:
        nombre, ln, r, p, sal, valor = huella.split("$")
        if nombre != "scrypt":
            return False
        calculada = _scrypt(clave, _desde_b64(sal), int(ln), int(r), int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(calculada, _desde_b64(valor))


_HUELLA_FALSA: str | None = None


def _gastar_tiempo(clave: str) -> None:
    """Verifica contra una huella cualquiera: así una cuenta que no existe tarda lo mismo que una contraseña mala."""
    global _HUELLA_FALSA
    if _HUELLA_FALSA is None or _HUELLA_FALSA.split("$")[1:4] != [str(x) for x in SCRYPT]:
        _HUELLA_FALSA = huella_clave(secrets.token_urlsafe(16))
    verificar_clave(clave, _HUELLA_FALSA)


def validar_clave(clave: str, correo: str = "") -> str | None:
    """Motivo por el que la contraseña no sirve, o None."""
    if len(clave) < CLAVE_MIN:
        return f"La contraseña debe tener al menos {CLAVE_MIN} caracteres. Una frase de varias palabras sirve."
    if len(clave) > CLAVE_MAX:
        return f"La contraseña admite hasta {CLAVE_MAX} caracteres."
    local = correo.split("@")[0].lower()
    if correo and (clave.lower() == correo.lower() or (len(local) >= 4 and local in clave.lower())):
        return "La contraseña no puede contener tu correo."
    if len(set(clave)) < 4:
        return "La contraseña repite demasiado los mismos caracteres."
    return None


def _huella_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


# ================================================================================ auditoría
def auditar(conn: Connection, actor: Usuario | None, accion: str, objetivo: int | None = None,
            detalle: str | None = None, ip: str | None = None) -> None:
    conn.execute(text("""
        INSERT INTO acceso.auditoria (actor_id, accion, objetivo_id, detalle, ip)
        VALUES (:a, :c, :o, :d, :ip)
    """), {"a": actor.id if actor and actor.id else None, "c": accion, "o": objetivo, "d": detalle, "ip": ip})


def auditoria(conn: Connection, limite: int = 300) -> list[dict[str, Any]]:
    return [dict(f) for f in conn.execute(text("""
        SELECT a.cuando, a.accion, a.detalle, a.ip, ua.nombre AS actor, ua.correo AS actor_correo,
               uo.nombre AS objetivo, uo.correo AS objetivo_correo
        FROM acceso.auditoria a
        LEFT JOIN acceso.usuarios ua ON ua.id = a.actor_id
        LEFT JOIN acceso.usuarios uo ON uo.id = a.objetivo_id
        ORDER BY a.id DESC LIMIT :n
    """), {"n": limite}).mappings()]


# ================================================================================ consultas
def obtener(conn: Connection, usuario_id: int) -> Usuario | None:
    fila = conn.execute(text(f"SELECT {_COLUMNAS} FROM acceso.usuarios WHERE id = :i"), {"i": usuario_id}).first()
    return _usuario(fila) if fila else None


def por_correo(conn: Connection, correo: str) -> Usuario | None:
    fila = conn.execute(text(f"SELECT {_COLUMNAS} FROM acceso.usuarios WHERE lower(correo) = lower(:c)"),
                        {"c": correo.strip()}).first()
    return _usuario(fila) if fila else None


def hay_superadmin(conn: Connection) -> bool:
    return bool(conn.execute(text(
        "SELECT 1 FROM acceso.usuarios WHERE rol = 'superadmin' AND estado = 'activa' LIMIT 1")).first())


def _superadmins_activos(conn: Connection) -> int:
    return conn.execute(text(
        "SELECT count(*) FROM acceso.usuarios WHERE rol = 'superadmin' AND estado = 'activa'")).scalar_one()


def listar(conn: Connection, actor: Usuario, estado: str = "pendiente", curso: str | None = None) -> list[Usuario]:
    """Las cuentas que `actor` puede ver en la gestión. Un docente solo ve estudiantes."""
    if not puede(actor, "ver_usuarios"):
        return []
    filtros, params = ["estado = :e"], {"e": estado}
    if not actor.es_admin:
        filtros.append("vinculo = 'estudiante' AND rol = 'usuario'")
    if curso:
        filtros.append("curso ILIKE :c")
        params["c"] = f"%{curso.strip()}%"
    filas = conn.execute(text(f"SELECT {_COLUMNAS} FROM acceso.usuarios WHERE {' AND '.join(filtros)} "
                              "ORDER BY creada_en DESC LIMIT 500"), params)
    return [_usuario(f) for f in filas]


def conteos(conn: Connection, actor: Usuario) -> dict[str, int]:
    """Cuántas cuentas hay en cada estado, con el mismo alcance de `listar`."""
    if not puede(actor, "ver_usuarios"):
        return {}
    filtro = "" if actor.es_admin else "WHERE vinculo = 'estudiante' AND rol = 'usuario'"
    filas = conn.execute(text(f"SELECT estado, count(*) AS n FROM acceso.usuarios {filtro} GROUP BY estado"))
    return {e: 0 for e in ESTADOS} | {f.estado: f.n for f in filas}


def cursos(conn: Connection) -> list[str]:
    return [f[0] for f in conn.execute(text(
        "SELECT DISTINCT curso FROM acceso.usuarios WHERE curso IS NOT NULL AND curso <> '' ORDER BY 1"))]


# ================================================================================ permisos
ACCIONES = ("aprobar", "rechazar", "desactivar", "reactivar", "rol", "permiso_docente", "permiso_api",
            "restablecer", "cerrar_sesiones")


def puede(actor: Usuario | None, accion: str, objetivo: Usuario | None = None, rol_nuevo: str | None = None) -> bool:
    """La única regla de quién puede hacer qué con las cuentas. `actor=None` nunca puede nada."""
    if actor is None or actor.estado != "activa":
        return False
    if accion == "ver_usuarios":
        return actor.es_admin or actor.es_docente
    if accion == "auditoria":
        return actor.es_admin
    if objetivo is None or accion not in ACCIONES:
        return False
    if objetivo.id == actor.id:
        return False                          # nadie se desactiva ni se cambia el rol a sí mismo
    if objetivo.es_super and not actor.es_super:
        return False                          # un administrador no actúa sobre un superadministrador
    estudiante = objetivo.vinculo == "estudiante" and objetivo.rol == "usuario"
    if accion in ("aprobar", "rechazar"):
        if objetivo.estado != "pendiente":
            return False
        if actor.es_admin:
            return rol_nuevo in (None, "usuario", "admin") or (rol_nuevo == "superadmin" and actor.es_super)
        return actor.es_docente and estudiante and rol_nuevo in (None, "usuario")
    if accion == "permiso_api":           # un docente ya usa la API por su permiso: no hace falta dárselo aparte
        return objetivo.rol == "usuario" and not objetivo.es_docente and (
            actor.es_admin or (actor.es_docente and estudiante))
    if accion in ("desactivar", "reactivar", "restablecer", "cerrar_sesiones"):
        requerido = {"desactivar": ("activa",), "reactivar": ("desactivada",), "restablecer": ("activa",),
                     "cerrar_sesiones": ("activa", "desactivada")}[accion]
        if objetivo.estado not in requerido:
            return False
        return actor.es_admin or (actor.es_docente and estudiante and objetivo.aprobada_por == actor.id)
    if accion == "permiso_docente":
        return actor.es_admin and objetivo.rol == "usuario" and objetivo.estado == "activa"
    if accion == "rol":
        if not actor.es_admin or rol_nuevo not in ROLES or rol_nuevo == objetivo.rol or objetivo.estado != "activa":
            return False
        return rol_nuevo != "superadmin" or actor.es_super
    return False


def acciones_posibles(actor: Usuario, objetivo: Usuario) -> set[str]:
    """Para dibujar solo los botones que la persona puede usar."""
    salida = {a for a in ACCIONES if a != "rol" and puede(actor, a, objetivo)}
    salida |= {f"rol:{r}" for r in ROLES if puede(actor, "rol", objetivo, r)}
    if puede(actor, "aprobar", objetivo, "admin"):
        salida.add("aprobar:admin")
    return salida


def _exigir(actor: Usuario | None, accion: str, objetivo: Usuario, rol_nuevo: str | None = None) -> None:
    # actor None es la línea de comandos: quien tiene acceso al servidor ya puede todo
    if actor is not None and not puede(actor, accion, objetivo, rol_nuevo):
        raise NoPermitido("No tienes permiso para hacer eso con esta cuenta.")


def _cargar(conn: Connection, usuario_id: int) -> Usuario:
    u = obtener(conn, usuario_id)
    if u is None:
        raise ErrorCuenta("La cuenta no existe.")
    return u


def _sin_dejar_sin_superadmin(conn: Connection, objetivo: Usuario) -> None:
    if objetivo.es_super and objetivo.estado == "activa" and _superadmins_activos(conn) <= 1:
        raise NoPermitido("Debe quedar al menos un superadministrador activo.")


# ================================================================================ alta y gestión
def _normalizar_correo(correo: str) -> str:
    return correo.strip().lower()


def validar_registro(correo: str, nombre: str, vinculo: str, clave: str, confirmar: str,
                     curso: str = "") -> str | None:
    correo = _normalizar_correo(correo)
    if not nombre.strip() or len(nombre.strip()) > 120:
        return "Escribe tu nombre completo (hasta 120 caracteres)."
    if not CORREO.match(correo):
        return "Escribe un correo válido."
    dominios = [d.lower().lstrip("@") for d in split_csv(get_settings().dominios_registro)]
    if dominios and correo.rsplit("@", 1)[1] not in dominios:
        return "Usa tu correo institucional: " + ", ".join("@" + d for d in dominios) + "."
    if vinculo not in VINCULOS:
        return "Elige tu vínculo con la universidad."
    if len(curso.strip()) > 80:
        return "El curso o grupo admite hasta 80 caracteres."
    if clave != confirmar:
        return "Las dos contraseñas no coinciden."
    return validar_clave(clave, correo)


def registrar(conn: Connection, correo: str, nombre: str, vinculo: str, clave: str, curso: str = "",
              ip: str | None = None) -> int | None:
    """Crea una solicitud pendiente. Si el correo ya existe no hace nada y devuelve None: quien llama responde lo mismo
    en los dos casos, para no revelar qué correos están registrados. Se valida antes con `validar_registro`."""
    purgar(conn)
    correo = _normalizar_correo(correo)
    if por_correo(conn, correo):
        auditar(conn, None, "registro_repetido", ip=ip)
        return None
    nuevo = conn.execute(text("""
        INSERT INTO acceso.usuarios (correo, nombre, vinculo, curso, clave_huella)
        VALUES (:c, :n, :v, nullif(:cu, ''), :h) RETURNING id
    """), {"c": correo, "n": nombre.strip(), "v": vinculo, "cu": curso.strip(), "h": huella_clave(clave)}).scalar_one()
    auditar(conn, None, "registro", nuevo, f"vínculo {vinculo}", ip)
    return nuevo


def crear(conn: Connection, correo: str, nombre: str, clave: str, rol: str = "usuario", vinculo: str = "otro",
          actor: Usuario | None = None) -> int:
    """Crea una cuenta ya activa (línea de comandos y pruebas). Valida el correo y la contraseña."""
    correo = _normalizar_correo(correo)
    if not CORREO.match(correo):
        raise ErrorCuenta("El correo no es válido.")
    if rol not in ROLES or vinculo not in VINCULOS:
        raise ErrorCuenta("Rol o vínculo desconocido.")
    if motivo := validar_clave(clave, correo):
        raise ErrorCuenta(motivo)
    if por_correo(conn, correo):
        raise ErrorCuenta("Ya existe una cuenta con ese correo.")
    nuevo = conn.execute(text("""
        INSERT INTO acceso.usuarios (correo, nombre, vinculo, rol, estado, clave_huella, aprobada_en, aprobada_por)
        VALUES (:c, :n, :v, :r, 'activa', :h, now(), :a) RETURNING id
    """), {"c": correo, "n": nombre.strip(), "v": vinculo, "r": rol, "h": huella_clave(clave),
           "a": actor.id if actor and actor.id else None}).scalar_one()
    auditar(conn, actor, "crear", nuevo, f"rol {rol}")
    return nuevo


def aprobar(conn: Connection, actor: Usuario | None, usuario_id: int, rol: str = "usuario", api: bool = False,
            ip: str | None = None) -> Usuario:
    u = _cargar(conn, usuario_id)
    _exigir(actor, "aprobar", u, rol)
    if u.estado != "pendiente":
        raise ErrorCuenta("La cuenta ya no está pendiente.")
    permisos = ["api"] if api and rol == "usuario" else []
    conn.execute(text("""
        UPDATE acceso.usuarios SET estado = 'activa', rol = :r, permisos = :p, aprobada_en = now(), aprobada_por = :a,
               estado_cambiado_en = now()
        WHERE id = :i
    """), {"r": rol, "p": permisos, "a": actor.id if actor and actor.id else None, "i": u.id})
    auditar(conn, actor, "aprobar", u.id, f"rol {rol}" + (", con API" if permisos else ""), ip)
    return _cargar(conn, u.id)


def rechazar(conn: Connection, actor: Usuario | None, usuario_id: int, ip: str | None = None) -> None:
    u = _cargar(conn, usuario_id)
    _exigir(actor, "rechazar", u)
    conn.execute(text("UPDATE acceso.usuarios SET estado = 'rechazada', estado_cambiado_en = now() WHERE id = :i"),
                 {"i": u.id})
    auditar(conn, actor, "rechazar", u.id, ip=ip)


def desactivar(conn: Connection, actor: Usuario | None, usuario_id: int, ip: str | None = None) -> None:
    u = _cargar(conn, usuario_id)
    _exigir(actor, "desactivar", u)
    _sin_dejar_sin_superadmin(conn, u)
    conn.execute(text("UPDATE acceso.usuarios SET estado = 'desactivada', estado_cambiado_en = now() WHERE id = :i"),
                 {"i": u.id})
    cerrar_sesiones(conn, u.id)
    auditar(conn, actor, "desactivar", u.id, ip=ip)


def reactivar(conn: Connection, actor: Usuario | None, usuario_id: int, ip: str | None = None) -> None:
    u = _cargar(conn, usuario_id)
    _exigir(actor, "reactivar", u)
    conn.execute(text("""
        UPDATE acceso.usuarios SET estado = 'activa', intentos = 0, bloqueada_hasta = NULL, estado_cambiado_en = now()
        WHERE id = :i
    """), {"i": u.id})
    auditar(conn, actor, "reactivar", u.id, ip=ip)


def cambiar_rol(conn: Connection, actor: Usuario | None, usuario_id: int, rol: str, ip: str | None = None) -> None:
    u = _cargar(conn, usuario_id)
    if rol not in ROLES:
        raise ErrorCuenta("Rol desconocido.")
    _exigir(actor, "rol", u, rol)
    if u.es_super and rol != "superadmin":
        _sin_dejar_sin_superadmin(conn, u)
    # al subir de rol, los permisos de usuario final sobran: el rol ya los incluye
    conn.execute(text("UPDATE acceso.usuarios SET rol = :r, permisos = CASE WHEN :r = 'usuario' THEN permisos "
                      "ELSE '{}' END WHERE id = :i"), {"r": rol, "i": u.id})
    cerrar_sesiones(conn, u.id)                # que vuelva a ingresar con el rol nuevo
    auditar(conn, actor, "rol", u.id, f"{u.rol} → {rol}", ip)


def fijar_permiso(conn: Connection, actor: Usuario | None, usuario_id: int, permiso: str, valor: bool,
                  ip: str | None = None) -> None:
    if permiso not in PERMISOS:
        raise ErrorCuenta("Permiso desconocido.")
    u = _cargar(conn, usuario_id)
    _exigir(actor, f"permiso_{permiso}", u)
    nuevos = sorted((set(u.permisos) | {permiso}) if valor else (set(u.permisos) - {permiso}))
    conn.execute(text("UPDATE acceso.usuarios SET permisos = :p WHERE id = :i"), {"p": nuevos, "i": u.id})
    if permiso == "api" and not valor:
        conn.execute(text("UPDATE acceso.claves_api SET revocada_en = now() "
                          "WHERE usuario_id = :i AND revocada_en IS NULL"), {"i": u.id})
    auditar(conn, actor, f"permiso_{permiso}", u.id, "dar" if valor else "quitar", ip)


def cambiar_clave(conn: Connection, usuario: Usuario, actual: str, nueva: str, confirmar: str,
                  token_actual: str | None = None, ip: str | None = None) -> None:
    huella = conn.execute(text("SELECT clave_huella FROM acceso.usuarios WHERE id = :i"),
                          {"i": usuario.id}).scalar_one()
    if not verificar_clave(actual, huella):
        raise ErrorCuenta("La contraseña actual no es correcta.")
    if nueva != confirmar:
        raise ErrorCuenta("Las dos contraseñas nuevas no coinciden.")
    if motivo := validar_clave(nueva, usuario.correo):
        raise ErrorCuenta(motivo)
    _poner_clave(conn, usuario.id, nueva)
    cerrar_sesiones(conn, usuario.id, excepto=token_actual)
    auditar(conn, usuario, "cambiar_clave", usuario.id, ip=ip)


def _poner_clave(conn: Connection, usuario_id: int, clave: str) -> None:
    conn.execute(text("UPDATE acceso.usuarios SET clave_huella = :h, intentos = 0, bloqueada_hasta = NULL "
                      "WHERE id = :i"), {"h": huella_clave(clave), "i": usuario_id})


def purgar(conn: Connection) -> None:
    """Borra lo que ya no sirve: sesiones y enlaces vencidos, y solicitudes rechazadas hace más de 30 días."""
    conn.execute(text("DELETE FROM acceso.sesiones WHERE vence < now()"))
    conn.execute(text("DELETE FROM acceso.enlaces WHERE vence < now() - interval '7 days'"))
    conn.execute(text("DELETE FROM acceso.usuarios WHERE estado = 'rechazada' "
                      "AND estado_cambiado_en < now() - make_interval(days => :d)"), {"d": RECHAZADAS_DIAS})


# ================================================================================ ingreso
def autenticar(conn: Connection, correo: str, clave: str, ip: str | None = None) -> Usuario | None:
    """La cuenta si el correo y la contraseña son correctos y está activa; si no, None, sin decir por qué."""
    fila = conn.execute(text(f"""
        SELECT {_COLUMNAS}, clave_huella, intentos, bloqueada_hasta > now() AS bloqueada
        FROM acceso.usuarios WHERE lower(correo) = lower(:c)
    """), {"c": correo.strip()}).first()
    if fila is None:
        _gastar_tiempo(clave)
        auditar(conn, None, "ingreso_fallido", detalle="correo no registrado", ip=ip)
        return None
    u = _usuario(fila)
    if fila.bloqueada:
        _gastar_tiempo(clave)
        auditar(conn, None, "ingreso_fallido", u.id, "cuenta bloqueada por intentos", ip)
        return None
    if not verificar_clave(clave, fila.clave_huella):
        intentos = fila.intentos + 1
        bloquear = intentos >= MAX_INTENTOS
        conn.execute(text("""
            UPDATE acceso.usuarios SET intentos = :n,
                   bloqueada_hasta = CASE WHEN :b THEN now() + make_interval(mins => :m) ELSE bloqueada_hasta END
            WHERE id = :i
        """), {"n": 0 if bloquear else intentos, "b": bloquear, "m": BLOQUEO_MIN, "i": u.id})
        auditar(conn, None, "ingreso_fallido", u.id, "bloqueo por intentos" if bloquear else "contraseña", ip)
        return None
    if u.estado != "activa":
        auditar(conn, None, "ingreso_fallido", u.id, f"cuenta {u.estado}", ip)
        return None
    conn.execute(text("UPDATE acceso.usuarios SET intentos = 0, bloqueada_hasta = NULL, ultimo_ingreso = now() "
                      "WHERE id = :i"), {"i": u.id})
    auditar(conn, u, "ingreso", u.id, ip=ip)
    return u


# ================================================================================ sesiones
def abrir_sesion(conn: Connection, usuario_id: int, ip: str | None = None) -> str:
    """Código nuevo en cada ingreso. La cookie lleva el código; la base, su huella."""
    s = get_settings()
    token = secrets.token_urlsafe(32)
    conn.execute(text("""
        INSERT INTO acceso.sesiones (huella, usuario_id, vence, ip)
        VALUES (:h, :u, now() + make_interval(hours => :horas), :ip)
    """), {"h": _huella_token(token), "u": usuario_id, "horas": s.sesion_horas, "ip": ip})
    return token


def usuario_de_sesion(conn: Connection, token: str | None) -> Usuario | None:
    """La cuenta de una sesión vigente: no vencida, usada en el plazo de inactividad y con la cuenta activa."""
    if not token or len(token) > 128:
        return None
    h = _huella_token(token)
    fila = conn.execute(text(f"""
        SELECT {", ".join("u." + c.strip() for c in _COLUMNAS.split(","))},
               s.ultimo_uso < now() - interval '1 minute' AS renovar
        FROM acceso.sesiones s JOIN acceso.usuarios u ON u.id = s.usuario_id
        WHERE s.huella = :h AND s.vence > now() AND u.estado = 'activa'
          AND s.ultimo_uso > now() - make_interval(mins => :m)
    """), {"h": h, "m": get_settings().sesion_inactividad_min}).first()
    if fila is None:
        return None
    if fila.renovar:                         # como mucho una escritura por minuto
        conn.execute(text("UPDATE acceso.sesiones SET ultimo_uso = now() WHERE huella = :h"), {"h": h})
    return _usuario(fila)


def cerrar_sesion(conn: Connection, token: str | None) -> None:
    if token:
        conn.execute(text("DELETE FROM acceso.sesiones WHERE huella = :h"), {"h": _huella_token(token)})


def cerrar_sesiones(conn: Connection, usuario_id: int, excepto: str | None = None) -> None:
    conn.execute(text("DELETE FROM acceso.sesiones WHERE usuario_id = :u AND huella <> :h"),
                 {"u": usuario_id, "h": _huella_token(excepto) if excepto else b""})


def sesiones_de(conn: Connection, usuario_id: int, token_actual: str | None = None) -> list[dict[str, Any]]:
    actual = _huella_token(token_actual) if token_actual else b""
    return [dict(f) for f in conn.execute(text("""
        SELECT creada_en, ultimo_uso, vence, ip, huella = :a AS actual
        FROM acceso.sesiones WHERE usuario_id = :u AND vence > now() ORDER BY creada_en DESC
    """), {"u": usuario_id, "a": actual}).mappings()]


# ================================================================================ restablecer la contraseña
def crear_enlace(conn: Connection, actor: Usuario | None, usuario_id: int, ip: str | None = None) -> str:
    """Enlace de un solo uso para poner una contraseña nueva. No hay correo: quien lo crea se lo entrega a la persona."""
    u = _cargar(conn, usuario_id)
    _exigir(actor, "restablecer", u)
    token = secrets.token_urlsafe(32)
    conn.execute(text("UPDATE acceso.enlaces SET usado_en = now() WHERE usuario_id = :u AND usado_en IS NULL"),
                 {"u": u.id})                              # solo vale el último enlace
    conn.execute(text("""
        INSERT INTO acceso.enlaces (huella, usuario_id, tipo, vence, creado_por)
        VALUES (:h, :u, 'restablecer', now() + make_interval(hours => :horas), :a)
    """), {"h": _huella_token(token), "u": u.id, "horas": ENLACE_HORAS, "a": actor.id if actor and actor.id else None})
    auditar(conn, actor, "enlace_restablecer", u.id, ip=ip)
    return token


def usuario_de_enlace(conn: Connection, token: str | None) -> Usuario | None:
    if not token or len(token) > 128:
        return None
    fila = conn.execute(text(f"""
        SELECT {", ".join("u." + c.strip() for c in _COLUMNAS.split(","))}
        FROM acceso.enlaces e JOIN acceso.usuarios u ON u.id = e.usuario_id
        WHERE e.huella = :h AND e.usado_en IS NULL AND e.vence > now() AND u.estado = 'activa'
    """), {"h": _huella_token(token)}).first()
    return _usuario(fila) if fila else None


def usar_enlace(conn: Connection, token: str, clave: str, confirmar: str, ip: str | None = None) -> Usuario:
    u = usuario_de_enlace(conn, token)
    if u is None:
        raise ErrorCuenta("El enlace ya se usó, venció o no es válido. Pide uno nuevo.")
    if clave != confirmar:
        raise ErrorCuenta("Las dos contraseñas no coinciden.")
    if motivo := validar_clave(clave, u.correo):
        raise ErrorCuenta(motivo)
    _poner_clave(conn, u.id, clave)
    conn.execute(text("UPDATE acceso.enlaces SET usado_en = now() WHERE huella = :h"), {"h": _huella_token(token)})
    cerrar_sesiones(conn, u.id)
    auditar(conn, u, "restablecer_clave", u.id, ip=ip)
    return u


# ================================================================================ claves de la API
def crear_clave_api(conn: Connection, usuario: Usuario, nombre: str, dias: int = CLAVE_API_DIAS,
                    ip: str | None = None) -> str:
    """Devuelve la clave completa. Solo se muestra esta vez: la base guarda su huella y el prefijo."""
    if not usuario.usa_api:
        raise NoPermitido("Tu cuenta no tiene el permiso para usar la API. Pídeselo a tu docente o a un administrador.")
    nombre = nombre.strip()
    if not nombre or len(nombre) > 60:
        raise ErrorCuenta("Ponle a la clave un nombre de hasta 60 caracteres, por ejemplo «RStudio portátil».")
    if not 1 <= dias <= CLAVE_API_DIAS_MAX:
        raise ErrorCuenta(f"La clave puede durar entre 1 y {CLAVE_API_DIAS_MAX} días.")
    activas = conn.execute(text("SELECT count(*) FROM acceso.claves_api WHERE usuario_id = :u "
                                "AND revocada_en IS NULL AND vence > now()"), {"u": usuario.id}).scalar_one()
    if activas >= CLAVES_API_MAX:
        raise ErrorCuenta(f"Tienes {CLAVES_API_MAX} claves activas. Revoca una antes de crear otra.")
    prefijo = secrets.token_hex(4)
    clave = f"pd_{prefijo}_{secrets.token_urlsafe(30)}"
    conn.execute(text("""
        INSERT INTO acceso.claves_api (usuario_id, nombre, prefijo, huella, vence)
        VALUES (:u, :n, :p, :h, now() + make_interval(days => :d))
    """), {"u": usuario.id, "n": nombre, "p": prefijo, "h": _huella_token(clave), "d": dias})
    auditar(conn, usuario, "clave_api_crear", usuario.id, f"pd_{prefijo}, {dias} días", ip)
    return clave


def usuario_de_clave_api(conn: Connection, clave: str | None) -> Usuario | None:
    """La cuenta dueña de una clave vigente, con su rol de hoy. Una cuenta desactivada o sin permiso «api» no entra."""
    if not clave or not CLAVE_API.match(clave):
        return None
    h = _huella_token(clave)
    fila = conn.execute(text(f"""
        SELECT {", ".join("u." + c.strip() for c in _COLUMNAS.split(","))},
               k.ultimo_uso IS NULL OR k.ultimo_uso < now() - interval '1 minute' AS renovar
        FROM acceso.claves_api k JOIN acceso.usuarios u ON u.id = k.usuario_id
        WHERE k.huella = :h AND k.revocada_en IS NULL AND k.vence > now() AND u.estado = 'activa'
    """), {"h": h}).first()
    if fila is None:
        return None
    u = _usuario(fila)
    if not u.usa_api:
        return None
    if fila.renovar:
        conn.execute(text("UPDATE acceso.claves_api SET ultimo_uso = now() WHERE huella = :h"), {"h": h})
    return u


def claves_api_de(conn: Connection, usuario_id: int) -> list[dict[str, Any]]:
    return [dict(f) for f in conn.execute(text("""
        SELECT id, nombre, 'pd_' || prefijo AS prefijo, creada_en, vence, ultimo_uso, revocada_en,
               revocada_en IS NULL AND vence > now() AS vigente
        FROM acceso.claves_api WHERE usuario_id = :u ORDER BY creada_en DESC
    """), {"u": usuario_id}).mappings()]


def revocar_clave_api(conn: Connection, usuario: Usuario, clave_id: int, ip: str | None = None) -> None:
    n = conn.execute(text("UPDATE acceso.claves_api SET revocada_en = now() WHERE id = :k AND usuario_id = :u "
                          "AND revocada_en IS NULL"), {"k": clave_id, "u": usuario.id}).rowcount
    if n:
        auditar(conn, usuario, "clave_api_revocar", usuario.id, ip=ip)
