"""Almacenamiento de archivos en S3, contra un S3 simulado (moto): no necesita Docker ni cuentas."""
from pathlib import Path

import pytest

from plataforma import almacen
from plataforma.almacen import AlmacenError
from plataforma.config import get_settings
from plataforma.ingestion.file import FileExtractor
from plataforma.registry.models import SourceSpec

CSV = b"id,nombre\n1,Ana\n2,Luis\n"


def test_sin_bucket_todo_sigue_siendo_local(monkeypatch):
    monkeypatch.setattr(get_settings(), "landing_bucket", None)
    assert not almacen.activo() and not almacen.es_s3("data/landing/x.csv")
    with pytest.raises(AlmacenError, match="PLATAFORMA_LANDING_BUCKET"):
        almacen.uri_destino("x.csv")
    with almacen.copia_local("data/landing/x.csv") as ruta:        # una ruta local se usa tal cual
        assert ruta == Path("data/landing/x.csv")


def test_direcciones_y_pertenencia_al_almacen(s3, monkeypatch):
    assert almacen.activo() and almacen.uri_destino("flores.csv") == "s3://plataforma-test/landing/flores.csv"
    assert almacen.partir("s3://b/a/b.csv") == ("b", "a/b.csv")
    with pytest.raises(AlmacenError, match="no es una dirección s3"):
        almacen.partir("https://sitio.com/x.csv")
    # solo es de la plataforma lo que está en su bucket y su prefijo
    assert almacen.en_almacen("s3://plataforma-test/landing/flores.csv")
    for ajeno in ("s3://otro-bucket/landing/flores.csv", "s3://plataforma-test/otra-carpeta/x.csv",
                  "s3://plataforma-test/landing-otro/x.csv", "s3://plataforma-test/landing/../secreto.csv",
                  "data/landing/x.csv", "https://sitio.com/x.csv"):
        assert not almacen.en_almacen(ajeno), ajeno
    monkeypatch.setattr(get_settings(), "landing_prefix", "")
    assert almacen.uri_destino("x.csv") == "s3://plataforma-test/x.csv" and almacen.en_almacen("s3://plataforma-test/x.csv")


def test_subir_leer_y_borrar(s3, tmp_path):
    local = tmp_path / "origen.csv"
    local.write_bytes(CSV)
    uri = almacen.uri_destino("flores.csv")
    assert not almacen.existe(uri)
    almacen.subir(local, uri)
    assert almacen.existe(uri) and s3.get_object(Bucket="plataforma-test", Key="landing/flores.csv")["Body"].read() == CSV
    with almacen.copia_local(uri) as copia:
        assert copia.suffix == ".csv" and copia.read_bytes() == CSV
    assert not copia.exists()                                        # el temporal se borra al salir
    almacen.borrar(uri)
    assert not almacen.existe(uri)
    almacen.borrar(uri)                                              # borrar lo que no existe no es un error


def test_errores_claros(s3, tmp_path):
    local = tmp_path / "x.csv"
    local.write_bytes(CSV)
    with pytest.raises(AlmacenError, match="bucket «no-existe» no existe"):
        almacen.subir(local, "s3://no-existe/landing/x.csv")
    with pytest.raises(AlmacenError, match="No se encontró s3://plataforma-test/landing/nada.csv"), \
            almacen.copia_local("s3://plataforma-test/landing/nada.csv"):
        pass


def test_el_extractor_lee_un_archivo_de_s3(s3):
    s3.put_object(Bucket="plataforma-test", Key="landing/gente.csv", Body=CSV)
    spec = SourceSpec.model_validate({
        "name": "gente", "description": "x", "type": "file",
        "connection": {"path": "s3://plataforma-test/landing/gente.csv", "format": "csv"}})
    paginas = list(FileExtractor(spec).pages())
    assert paginas == [[{"id": 1, "nombre": "Ana"}, {"id": 2, "nombre": "Luis"}]]


def test_sin_boto3_el_mensaje_dice_como_instalarlo(monkeypatch):
    import builtins
    original = builtins.__import__

    def sin_boto3(nombre, *a, **k):
        if nombre == "boto3":
            raise ImportError
        return original(nombre, *a, **k)
    almacen._cliente.cache_clear()
    monkeypatch.setattr(builtins, "__import__", sin_boto3)
    with pytest.raises(AlmacenError, match=r"plataforma-datos\[aws\]"):
        almacen._cliente()
    almacen._cliente.cache_clear()
