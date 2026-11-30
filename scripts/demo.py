"""Carga datos de ejemplo (Paraguay, guaraníes) para probar el sistema.

Crea (o reusa) la empresa «Demo SA» y carga los datos en SU base, que es la
que muestra la interfaz web al elegirla. Antes iban a la base de control y en
la web no aparecían en ningún lado.

Las facturas, cobros/pagos, movimientos de inventario y nóminas generan sus
asientos automáticamente. IVA general de Paraguay: 10%.
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from contabilidad import (conectar, config, terceros, cartera, bancos, inventario,
                          nomina, ruc, facturacion_electronica as fe, integraciones,
                          centros, activos, facturas, notas, retenciones)
from contabilidad.facturas import Item
from contabilidad.asientos import Linea, registrar, asegurar_ejercicio


EMPRESA_DEMO = "Demo SA"


def _empresa_demo() -> str:
    """slug de la empresa demo; la crea si no existe."""
    from contabilidad import empresas, inicializar
    ctl = conectar()
    try:
        inicializar(ctl)
        fila = ctl.execute("SELECT slug FROM empresa WHERE nombre = ?", (EMPRESA_DEMO,)).fetchone()
        if fila:
            return fila[0]
        return empresas.crear(ctl, EMPRESA_DEMO, usuario="demo")["slug"]
    finally:
        ctl.close()


def main() -> None:
    from contabilidad.db import conectar_empresa
    slug = _empresa_demo()
    con = conectar_empresa(slug)
    if con.execute("SELECT COUNT(*) FROM factura").fetchone()[0]:
        print(f"La empresa {EMPRESA_DEMO} ya tiene datos de ejemplo; no se cargan de nuevo.")
        con.close()
        return
    y = date.today().year
    asegurar_ejercicio(con, y)

    # --- asientos directos ---
    registrar(con, f"{y}-01-02", "Aporte inicial de capital", [
        Linea("5720", debe=100_000_000), Linea("1000", haber=100_000_000),
    ])
    # --- centros de costo ---
    centros.crear(con, "VENTAS", "Departamento comercial")
    centros.crear(con, "ADMIN", "Administración")

    registrar(con, f"{y}-01-31", "Alquiler del local (IVA 10%)", [
        Linea("6210", debe=2_000_000, centro="VENTAS"),
        Linea("6210", debe=1_000_000, centro="ADMIN"),
        Linea("4700", debe=300_000), Linea("5720", haber=3_300_000),
    ])

    # --- terceros y facturas ---
    cli = terceros.crear(con, "CLIENTE", "Comercial Aurora SA",
                         nif=ruc.con_dv("80012345"), dias_pago=30)
    prov = terceros.crear(con, "PROVEEDOR", "Distribuidora del Este SRL",
                          nif=ruc.con_dv("80098765"), dias_pago=60)

    fv1 = facturas.registrar(con, "VENTA", cli, "001-001-0000001", f"{y}-01-15",
                             [Item("Mercadería surtida", 19_800_000, 1, 0.10)],
                             timbrado="12345678", condicion="CREDITO")
    fv2 = facturas.registrar(con, "VENTA", cli, "001-001-0000002", f"{y}-02-10",
                             [Item("Servicio de instalación", 6_600_000, 1, 0.10)],
                             timbrado="12345678", condicion="CREDITO")
    facturas.registrar(con, "COMPRA", prov, "002-001-0000050", f"{y}-01-10",
                       [Item("Servicios de logística", 13_200_000, 1, 0.10)],
                       timbrado="87654321", condicion="CREDITO", cuenta="6290")
    # nota de crédito por devolución parcial de la FV2
    notas.registrar(con, "NC", "VENTA", cli, "001-001-9000001", f"{y}-02-18",
                    [Item("Devolución de mercadería", 1_100_000, 1, 0.10)],
                    factura_id=fv2, timbrado="12345678", motivo="DEVOLUCION")

    d1 = facturas.obtener(con, fv1)["documento_id"]
    cartera.aplicar(con, d1, 19_800_000, f"{y}-01-20", medio="banco")  # cobro total de FV1
    # cobro parcial de FV2 en el que el cliente nos practica una retención de IVA
    cartera.aplicar(con, facturas.obtener(con, 2)["documento_id"], 3_000_000,
                    f"{y}-02-20", medio="banco",
                    retencion_iva=82_000, ret_numero="002-001-0000777", ret_timbrado="80099999")

    # --- retención de IVA al pagar al proveedor (somos agente de retención) ---
    config.set(con, "es_agente_retencion", "1")
    dc = facturas.obtener(con, 3)["documento_id"]                       # factura de compra 002-001-0000050
    ret = retenciones.calcular(con, iva_factura=1_200_000)             # 30% del IVA
    cartera.aplicar(con, dc, 13_200_000, f"{y}-02-12", medio="banco",
                    retencion_iva=ret["iva"], ret_numero="001-001-0000001", ret_timbrado="80088888")
    print(f"Retención de IVA practicada: {config.formato(con, ret['iva'])} (comprobante 001-001-0000001)")

    # --- inventario y costeo ---
    pa = inventario.crear_producto(con, "CAM-AZ", "Camiseta azul", "PROMEDIO", stock_minimo=20)
    pb = inventario.crear_producto(con, "PAN-NE", "Pantalón negro", "FIFO", stock_minimo=10)
    inventario.entrada(con, pa, f"{y}-01-05", 100, 40_000, contrapartida="4000")
    inventario.entrada(con, pa, f"{y}-01-25", 100, 60_000, contrapartida="4000")   # coste medio 50.000
    inventario.entrada(con, pb, f"{y}-01-08", 40, 150_000, contrapartida="4000")
    inventario.entrada(con, pb, f"{y}-01-28", 40, 180_000, contrapartida="4000")
    inventario.salida(con, pa, f"{y}-02-10", 120, concepto="Venta camisetas")
    inventario.salida(con, pb, f"{y}-02-12", 50, concepto="Venta pantalones")
    inventario.ajuste(con, pa, f"{y}-02-28", 78, concepto="Recuento: 2 uds. de merma")

    # --- nómina (Paraguay: IPS 9% obrero / 16,5% patronal) ---
    e1 = nomina.crear_empleado(con, "Juan Giménez", 3_500_000, ci="1234567",
                               fecha_ingreso=f"{y-2}-03-01", cargo="Vendedor", hijos=1)
    e2 = nomina.crear_empleado(con, "María Fernández", 5_200_000, ci="7654321",
                               fecha_ingreso=f"{y-1}-06-15", cargo="Administración")
    for emp in (e1, e2):
        nid = nomina.calcular(con, emp, f"{y}-01", f"{y}-02-05",
                              {"horas_extra_diurnas": 8} if emp == e1 else None)
        nomina.contabilizar(con, nid)
        nomina.pagar(con, nid, f"{y}-02-05")

    ls = nomina.libro_sueldos(con, f"{y}-01")
    pi = nomina.planilla_ips(con, f"{y}-01")
    print(f"Nómina {y}-01: {len(ls['empleados'])} empleados, "
          f"líquido total ₲ {ls['totales']['liquido']:,.0f}, "
          f"IPS a ingresar ₲ {pi['total_a_ingresar']:,.0f}")

    # --- conciliación bancaria ---
    cb = bancos.crear_cuenta_bancaria(con, "Banco principal", "5720", iban="PY00BANK0000000001")
    bancos.crear_regla(con, "COMISION", "6290", signo="-", concepto_asiento="Comisión bancaria")
    ruta_csv = Path(__file__).with_name("extracto_demo.csv")
    filas = [
        (f"{y}-01-02", "100000000", "ABONO APORTE SOCIOS", "TRF001", "100000000"),
        (f"{y}-01-20", "19800000", "TRANSF COMERCIAL AURORA SA FAC-001-001-0000001", "TRF014", "119800000"),
        (f"{y}-01-31", "-3300000", "PAGO ALQUILER LOCAL", "REC031", "116500000"),
        (f"{y}-01-31", "-45000", "COMISION MANTENIMIENTO CUENTA", "COM031", "116455000"),
        (f"{y}-02-20", "3000000", "TRANSF COMERCIAL AURORA SA FAC-001-001-0000002", "TRF040", "119455000"),
    ]
    with open(ruta_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["fecha", "importe", "concepto", "referencia", "saldo"])
        w.writerows(filas)
    bancos.importar_extracto_csv(con, cb, str(ruta_csv))
    auto = bancos.conciliar_automatico(con, cb)
    bancos.aplicar_reglas(con, cb)
    print(f"Conciliación banco: {len(auto['conciliados'])} automáticas + 1 por regla")

    # --- facturación electrónica (SIFEN, transmisor simulado) ---
    config.set(con, "fe_ruc", "80017578")
    config.set(con, "fe_dv", str(ruc.digito_verificador("80017578")))
    config.set(con, "fe_razon_social", "Aranduka")
    config.set(con, "moneda_simbolo", "Gs")
    de_id = fe.emitir_desde_documento(con, facturas.obtener(con, fv1)["documento_id"])
    tr = fe.transmitir(con, de_id)
    print(f"Factura electrónica {fe.kude(con, de_id)['numero']}  CDC {fe.kude(con, de_id)['cdc']}  -> {tr['estado']}")

    # --- integración e-commerce: recibir y procesar una venta ---
    tienda = integraciones.crear_integracion(con, "tienda-web", "ECOMMERCE", "Tienda Web",
                                             config_json={"emitir_de": True})
    integraciones.registrar_evento(con, "tienda-web", "ORD-2026-0042", "venta", {
        "fecha": f"{y}-03-02", "numero": "001-002-0000001", "timbrado": "12345678",
        "cliente": {"nombre": "Cliente Online SRL", "ruc": ruc.con_dv("80090001")},
        "items": [{"sku": "CAM-AZ", "cantidad": 5, "precio_unitario": 90_000, "iva": 0.10,
                   "descripcion": "Camiseta azul"}],
        "pagado": True, "medio_pago": "tarjeta",
    })
    res = integraciones.procesar_pendientes(con, "tienda-web")
    print(f"Integración tienda-web: {len(res['procesados'])} evento(s) procesado(s), "
          f"{len(res['errores'])} error(es)")

    # --- activos fijos y depreciación ---
    pc = activos.alta_activo(con, "Notebooks (5 uds.)", f"{y}-01-05", 30_000_000, 36,
                             categoria="Equipos de computación", cuenta_activo="2170",
                             centro_costo="ADMIN", contrapartida="4000", generar_asiento=True)
    activos.alta_activo(con, "Mobiliario de oficina", f"{y}-01-05", 12_000_000, 120,
                        categoria="Muebles y útiles", cuenta_activo="2180",
                        centro_costo="ADMIN", contrapartida="4000", generar_asiento=True)
    for m in (1, 2):
        activos.depreciar_periodo(con, y, m)
    lib = activos.libro_activos(con)
    print(f"Activos fijos: {len(lib['activos'])} bienes, valor neto ₲ {lib['total_neto']:,.0f}")

    rc = centros.resultado_por_centro(con, f"{y}-01-01", f"{y}-12-31")
    print("Resultado por centro: " + " · ".join(
        f"{c['centro']} {c['resultado']:,.0f}" for c in rc["centros"]))

    print(f"Datos de ejemplo cargados en la empresa «{EMPRESA_DEMO}» (moneda: guaraníes). "
          f"En la web, elegila en la lista de empresas. Por consola: "
          f"python -m scripts.reportes --empresa {slug} balance-general")
    con.close()


if __name__ == "__main__":
    main()
