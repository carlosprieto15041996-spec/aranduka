"""Núcleo contable de partida doble (sin dependencias externas)."""
from .db import conectar, inicializar
from . import (cuentas, asientos, reportes, terceros, cartera, bancos, inventario,
               nomina, config, paraguay, dashboard, ruc, facturacion_electronica,
               integraciones, seguridad, backups, cierre, libros_fiscales,
               liquidaciones, centros, activos, facturas, notas, ocr, importar,
               marangatu, retenciones, empresas, estudio, padron, honorarios, anticipos,
               notificaciones)

__all__ = ["conectar", "inicializar", "cuentas", "asientos", "reportes",
           "terceros", "cartera", "bancos", "inventario", "nomina", "config",
           "paraguay", "dashboard", "ruc", "facturacion_electronica", "integraciones",
           "seguridad", "backups", "cierre", "libros_fiscales", "liquidaciones",
           "centros", "activos", "facturas", "notas", "ocr", "importar", "marangatu",
           "retenciones", "empresas", "estudio", "padron", "honorarios", "anticipos", "notificaciones"]
