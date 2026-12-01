import boto3
import pytest
from moto import mock_aws

from plataforma import almacen, seguridad, usuarios
from plataforma.config import get_settings


@pytest.fixture(autouse=True)
def modo_local(monkeypatch):
    """Las pruebas corren como el compose local, sin ingreso; las de acceso pasan al modo «usuarios»."""
    monkeypatch.setattr(get_settings(), "acceso", "abierto_local")
    monkeypatch.setattr(get_settings(), "api_keys", "")
    monkeypatch.setattr(get_settings(), "admin_keys", "")
    monkeypatch.setattr(seguridad, "HOSTS_LOCALES", seguridad.HOSTS_LOCALES | {"testserver"})
    # scrypt con menos memoria: las pruebas crean muchas cuentas. La huella guarda sus parámetros, así que verifica igual.
    monkeypatch.setattr(usuarios, "SCRYPT", (10, 8, 1))
    seguridad.intentos_registro.reiniciar()
    # quién origina las solicitudes a S3: los comandos de la terminal lo fijan en el hilo de las pruebas
    token = almacen.uso.set(None)
    yield
    almacen.uso.reset(token)


@pytest.fixture
def s3(monkeypatch):
    """Un S3 simulado en memoria (moto) con el bucket de la plataforma ya creado y configurado."""
    for var, valor in (("AWS_ACCESS_KEY_ID", "test"), ("AWS_SECRET_ACCESS_KEY", "test"),
                       ("AWS_DEFAULT_REGION", "us-east-1")):
        monkeypatch.setenv(var, valor)
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    almacen._cliente.cache_clear()
    with mock_aws():
        cliente = boto3.client("s3")
        cliente.create_bucket(Bucket="plataforma-test")
        cliente.create_bucket(Bucket="otro-bucket")
        monkeypatch.setattr(get_settings(), "landing_bucket", "plataforma-test")
        monkeypatch.setattr(get_settings(), "landing_prefix", "landing")
        yield cliente
    almacen._cliente.cache_clear()
