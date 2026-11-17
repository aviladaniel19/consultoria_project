"""Informe de costo del S3 simulado (analisis/informe_costo_aws.py): log, tarifas, línea de tiempo y HTML."""
from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

RUTA = Path(__file__).resolve().parent.parent / "analisis" / "informe_costo_aws.py"


@pytest.fixture(scope="module")
def m():
    spec = importlib.util.spec_from_file_location("informe_costo_aws", RUTA)
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = modulo  # los dataclass con anotaciones en texto buscan su módulo aquí
    spec.loader.exec_module(modulo)
    yield modulo
    sys.modules.pop(spec.name, None)


def linea(op: str, estado: int = 200, hora: str = "03:12:24", servicio: str = "s3") -> str:
    return (f"2026-11-17T{hora}.322628617Z 2026-11-17T{hora}.322  INFO --- [et.reactor-0] "
            f"localstack.request.aws     : AWS {servicio}.{op} => {estado}")


def test_parsear_logs_toma_solo_las_solicitudes_de_aws(m):
    texto = "\n".join([
        linea("PutObject"),
        "2026-11-17T03:12:25.000000000Z Ready.",
        linea("HeadObject", 404, "03:12:26"),
        linea("GetCallerIdentity", servicio="sts"),
        "AWS s3.GetObject => 200",  # sin marca de tiempo (log guardado sin --timestamps)
    ])
    eventos = m.parsear_logs(texto)
    assert [(e.servicio, e.operacion, e.estado) for e in eventos] == [
        ("s3", "PutObject", 200), ("s3", "HeadObject", 404), ("sts", "GetCallerIdentity", 200), ("s3", "GetObject", 200)]
    # Docker da nanosegundos: se conservan hasta los microsegundos y la hora queda en UTC
    assert eventos[0].momento == datetime(2026, 11, 17, 3, 12, 24, 322628, tzinfo=UTC)
    assert eventos[3].momento is None


@pytest.mark.parametrize("operacion, grupo", [
    ("PutObject", "put_list"), ("CopyObject", "put_list"), ("ListObjectsV2", "put_list"), ("ListBuckets", "put_list"),
    ("CreateBucket", "put_list"), ("CompleteMultipartUpload", "put_list"),
    ("GetObject", "get"), ("HeadObject", "get"), ("HeadBucket", "get"), ("GetBucketLocation", "get"),
    ("DeleteObject", "gratis"), ("DeleteObjects", "gratis"), ("AbortMultipartUpload", "gratis"),
])
def test_clasificar_el_tipo_de_cobro(m, operacion, grupo):
    assert m.clasificar(operacion) == grupo


def test_resumir_cuenta_operaciones_errores_y_otros_servicios(m):
    eventos = m.parsear_logs("\n".join([
        linea("PutObject"), linea("PutObject"), linea("HeadObject", 404), linea("DeleteObject", 204),
        linea("GetCallerIdentity", servicio="sts")]))
    r = m.resumir(eventos)
    assert r.total == 4 and r.errores == 1
    assert r.por_operacion[0] == ("PutObject", 2, "put_list")
    assert r.por_grupo == {"put_list": 2, "get": 1, "gratis": 1}
    assert r.otros_servicios == {"sts": 1}


def costo(conceptos, clave):
    return next(c.costo for c in conceptos if c.clave == clave)


def test_calcular_con_las_tarifas_de_virginia(m):
    t = m.TARIFAS["us-east-1"]
    c = m.calcular(t, put_list=1000, get=10000, gratis=5000, gb_almacenados=1, gb_salida=0)
    assert costo(c, "put_list") == pytest.approx(0.005)  # US$ 0,005 por cada 1.000 PUT/COPY/POST/LIST
    assert costo(c, "get") == pytest.approx(0.004)  # US$ 0,0004 por cada 1.000 GET: 10.000 -> 0,004
    assert costo(c, "almacenamiento") == pytest.approx(0.023)
    assert costo(c, "gratis") == 0
    assert m.total(c) == pytest.approx(0.032)


def test_la_transferencia_cobra_solo_lo_que_pasa_de_los_gb_gratis(m):
    t = m.TARIFAS["us-east-1"]
    assert costo(m.calcular(t, put_list=0, get=0, gb_almacenados=0, gb_salida=100), "salida") == 0
    assert costo(m.calcular(t, put_list=0, get=0, gb_almacenados=0, gb_salida=150), "salida") == pytest.approx(50 * 0.09)


def test_sao_paulo_cuesta_mas_que_virginia(m):
    args = {"put_list": 1000, "get": 1000, "gb_almacenados": 10, "gb_salida": 200}
    assert m.total(m.calcular(m.TARIFAS["sa-east-1"], **args)) > m.total(m.calcular(m.TARIFAS["us-east-1"], **args))


def test_proyeccion_del_escenario_por_defecto(m):
    t = m.TARIFAS["us-east-1"]
    c = m.proyectar(t, m.Escenario())  # 20 fuentes de 5 MB, 4 actualizaciones al mes, la API fuera de AWS
    assert costo(c, "almacenamiento") == pytest.approx(20 * 5 / 1024 * 0.023)
    assert next(x.cantidad for x in c if x.clave == "put_list") == 80
    assert next(x.cantidad for x in c if x.clave == "get") == 160
    assert next(x.cantidad for x in c if x.clave == "salida") == pytest.approx(80 * 5 / 1024)
    assert costo(c, "salida") == 0  # 0,39 GB: dentro de los 100 GB gratis
    assert m.total(c) == pytest.approx(0.0027105, abs=1e-6)
    # dentro de AWS no hay transferencia de salida
    assert next(x.cantidad for x in m.proyectar(t, m.Escenario(fuera_de_aws=False)) if x.clave == "salida") == 0


def test_la_linea_de_tiempo_elige_el_intervalo_mas_fino_que_cabe(m):
    corto = [m.Evento(datetime(2026, 11, 17, 3, 12, s, tzinfo=UTC), "s3", "PutObject", 200) for s in (0, 5, 40)]
    nombre, seg, cols = m.linea_de_tiempo(corto)
    assert (nombre, seg) == ("10 segundos", 10)
    assert sum(c.total for c in cols) == 3

    largo = [m.Evento(datetime(2026, 11, 17, h, 0, 0, tzinfo=UTC), "s3", "GetObject", 200) for h in (1, 3)]
    nombre, seg, cols = m.linea_de_tiempo(largo)
    assert nombre == "5 minutos" and len(cols) <= 40
    assert sum(c.total for c in cols) == 2
    assert all(set(c.cuentas) == {"put_list", "get", "gratis"} for c in cols)


def test_sin_marcas_de_tiempo_no_hay_linea(m):
    assert m.linea_de_tiempo(m.parsear_logs("AWS s3.GetObject => 200")) is None


def test_formato_en_espanol(m):
    assert m.usd(0) == "US$ 0,00"
    assert m.usd(0.000087) == "US$ 0,000087"
    assert m.usd(0.0004) == "US$ 0,0004"
    assert m.usd(0.00000001) == "< US$ 0,000001"
    assert m.usd(1234.5) == "US$ 1234,50"
    assert m.usd(12345.6) == "US$ 12.345,60"
    assert m.usd_tarifa(0.023) == "US$ 0,023"
    assert m.usd_tarifa(0.0405) == "US$ 0,0405"
    assert m.usd_tarifa(0.00056) == "US$ 0,00056"
    assert m.usd_tarifa(0.09) == "US$ 0,09"
    assert m.tam(12345) == "12,1 KB"  # un decimal desde 10; dos por debajo
    assert m.tam(5000) == "4,88 KB"
    assert m.tam(512) == "512 B"
    assert m.solicitudes(1) == "1 solicitud" and m.solicitudes(2) == "2 solicitudes"


def test_el_html_escapa_lo_que_viene_del_bucket_del_log_y_de_docker(m):
    malo = "</script><img src=x onerror=alert(1)>"
    texto = "\n".join([linea("PutObject"), linea("GetObject", hora="03:12:30")])
    inf = m.Informe(
        generado=datetime(2026, 11, 17, 3, 30, tzinfo=UTC), endpoint="http://localhost:4566", bucket=malo,
        objetos=[{"clave": malo, "bytes": 2048, "modificado": datetime(2026, 11, 17, 3, 12, tzinfo=UTC), "clase": "STANDARD"}],
        solicitudes=m.resumir(m.parsear_logs(texto)), linea=m.linea_de_tiempo(m.parsear_logs(texto)),
        recursos=[{"nombre": malo, "bytes": 1e8, "cpu": "1%", "porcentaje_memoria": "2%"}],
        escenario=m.Escenario(), avisos=[malo])
    pagina = m.construir_html(inf)
    assert "<img src=x" not in pagina
    assert pagina.count("</script>") == 2  # solo las dos etiquetas propias (datos y código)
    assert "&lt;/script&gt;&lt;img src=x" in pagina
    assert 'lang="es"' in pagina and 'name="color-scheme"' in pagina


def test_el_html_funciona_con_el_bucket_y_el_log_vacios(m):
    inf = m.Informe(generado=datetime(2026, 11, 17, tzinfo=UTC), endpoint="http://x", bucket="b", objetos=[],
                    solicitudes=m.resumir([]), linea=None, recursos=[], escenario=m.Escenario(), avisos=[])
    pagina = m.construir_html(inf)
    assert "El bucket está vacío" in pagina and "no tiene solicitudes a S3" in pagina
    assert "US$ 0,00" in pagina
