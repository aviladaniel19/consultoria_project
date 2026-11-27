from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="PLATAFORMA_", extra="ignore")

    database_url: str = "postgresql+psycopg://plataforma:plataforma@localhost:5432/plataforma"
    sources_dir: Path = Path("sources")
    # Proyecto dbt; su manifiesto (target/manifest.json) da el linaje de los modelos
    transform_dir: Path = Path("transform")
    origen_batch_size: int = 2000
    http_user_agent: str = "plataforma-datos/0.1"
    # Carpeta donde la plataforma web guarda los archivos que se suben
    landing_dir: Path = Path("data/landing")
    # Bucket de S3 donde se guardan los archivos de las fuentes al publicarlas. Vacío = disco local
    # (landing_dir). Funciona con AWS o con un emulador (AWS_ENDPOINT_URL); ver README.
    landing_bucket: str | None = None
    landing_prefix: str = "landing"
    max_subida_mb: int = 200
    # Permite conectar desde la web APIs en redes privadas (p. ej. servicios internos de la
    # universidad). Por defecto solo APIs públicas, para que nadie apunte a la red interna.
    permitir_redes_privadas: bool = False
    # Filas que el motor de calidad MinTIC lee de la tabla publicada; por encima, una muestra aleatoria.
    calidad_max_filas: int = 200_000
    # Cómo se entra. «claves» (por defecto) deja cerrado el servicio si no hay claves. «abierto_local» no pide
    # nada y solo atiende a localhost: lo usa el docker-compose local, que publica el puerto solo en este equipo.
    acceso: Literal["claves", "abierto_local"] = "claves"
    # Claves de la API separadas por coma. Si hay claves se exigen siempre, también en «abierto_local».
    api_keys: str = ""
    # Claves que además permiten cargar, actualizar y eliminar fuentes desde la web.
    admin_keys: str = ""
    # Orígenes web autorizados a llamar la API desde un navegador, separados por coma.
    cors_origins: str = ""
    # Conexión del servidor MCP; conviene un usuario creado con `plataforma crear-lector`.
    mcp_database_url: str | None = None
    # Clave secreta para seudonimizar columnas con datos personales (gobernanza). Sin ella no se
    # publica ninguna columna marcada para seudonimizar. Cambiarla cambia todos los seudónimos.
    sal_seudonimos: SecretStr | None = None

    @field_validator("database_url", "mcp_database_url", mode="after")
    @classmethod
    def _driver_psycopg(cls, v: str | None) -> str | None:
        return url_postgres(v)


def url_postgres(url: str | None) -> str | None:
    """Convierte la URL de conexión al formato de SQLAlchemy con el driver `psycopg` (v3).

    Render, Heroku y la mayoría de los servicios entregan `postgres://` o `postgresql://`, que
    SQLAlchemy asocia a psycopg2. La plataforma usa psycopg 3, así que se cambia el esquema.
    """
    if not url:
        return url
    for prefijo in ("postgres://", "postgresql://"):
        if url.startswith(prefijo):
            return "postgresql+psycopg://" + url[len(prefijo):]
    return url


def split_csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def claves_acceso() -> list[str]:
    """Claves que permiten consultar: las de lectura y las de administración."""
    s = get_settings()
    return split_csv(s.api_keys) + split_csv(s.admin_keys)


def acceso_abierto() -> bool:
    """Sin ingreso: solo cuando se pidió expresamente el modo local y no hay claves. Si falta configurar, cerrado."""
    return get_settings().acceso == "abierto_local" and not claves_acceso()


@lru_cache
def get_settings() -> Settings:
    return Settings()
