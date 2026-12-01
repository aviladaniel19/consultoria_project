"""Recibo de AWS: lo que el servicio le pidió al emulador de S3 (LocalStack) en cada sesión, valorado con las tarifas
públicas de S3, y la comparación con lo que registró el log del emulador. Solo para administración.

El emulador no cobra: el recibo estima cuánto costaría lo mismo en AWS real. Las cuentas salen de `meta.uso_s3`
(ver `almacen.py`) y se calculan en `costos_aws.recibo`.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Connection

from .. import almacen, costos_aws
from ..almacen import AlmacenError
from .rutas import admin, conexion, hay_sesion, no_encontrado, render

router = APIRouter(include_in_schema=False)
AYUDAS = {"usd": costos_aws.usd, "num": costos_aws.num, "tamano": costos_aws.tamano, "cantidad": costos_aws.cantidad}


@router.get("/recibo-aws")
def sesiones_aws(request: Request, _a: None = Depends(admin), conn: Connection = Depends(conexion)):
    filas = costos_aws.sesiones(conn)
    for f in filas:
        r = costos_aws.recibo(conn, f["id"])
        f["total"], f["coincide"] = r.total, r.coincide
    return render(request, "recibo_aws_sesiones.html", seccion="recibo", con_sesion=hay_sesion(request),
                  sesiones=filas, emulador=almacen.endpoint_emulador(), actual=almacen.sesion_emulador(), **AYUDAS)


@router.get("/recibo-aws/{sesion}")
def recibo_aws(request: Request, sesion: str, region: str = costos_aws.REGION_PREDETERMINADA, en_aws: bool = False,
               _a: None = Depends(admin), conn: Connection = Depends(conexion)):
    r = costos_aws.recibo(conn, sesion, region, fuera_de_aws=not en_aws)
    if r is None:
        return no_encontrado(request, "No hay una sesión del emulador con ese número.", hay_sesion(request))
    medido, aviso = None, None
    if r.en_curso and almacen.endpoint_emulador() and r.sesion.get("bucket"):
        try:            # el bucket de hoy, para contrastar lo calculado; estas lecturas no entran al recibo
            objetos = almacen.listar_bucket(r.sesion["bucket"])
            medido = {"objetos": len(objetos), "bytes": sum(o["bytes"] for o in objetos)}
        except AlmacenError as e:
            aviso = str(e)
    return render(request, "recibo_aws.html", seccion="recibo", con_sesion=hay_sesion(request), r=r, medido=medido,
                  aviso=aviso, regiones=costos_aws.TARIFAS, en_aws=en_aws, causas=costos_aws.CAUSAS_DIFERENCIA,
                  fecha_tarifas=costos_aws.TARIFAS_FECHA, grupos=costos_aws.GRUPOS, **AYUDAS)
