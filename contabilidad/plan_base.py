"""Plan de cuentas de arranque.

Codificación interna de estilo PGC (los códigos son solo identificadores: el
código los usa en asientos automáticos, reportes y tests), con nomenclatura
adaptada a Paraguay (IVA crédito/débito fiscal, IPS, IRP).

Lo que ve el usuario es la numeración paraguaya (`CODIGO_PY`): 1 Activo,
2 Pasivo, 3 Patrimonio neto, 4 Ingresos, 5 Egresos, en niveles decimales
(1.01.01.001). Se guarda en `cuenta.codigo_py` y se completa sola en las bases
existentes (db.inicializar).

Formato: (codigo, nombre, naturaleza, codigo_padre). Ordenado de padres a hijos.
"""

PLAN_BASE = [
    # --- ACTIVO ---
    ("2", "Activo no corriente", "ACTIVO", None),
    ("21", "Bienes de uso", "ACTIVO", "2"),
    ("2170", "Equipos de computación", "ACTIVO", "21"),
    ("2180", "Muebles y útiles", "ACTIVO", "21"),
    ("2190", "Rodados / vehículos", "ACTIVO", "21"),
    ("2800", "Depreciación acumulada de bienes de uso", "ACTIVO", None),

    ("3", "Existencias", "ACTIVO", None),
    ("3000", "Mercaderías", "ACTIVO", "3"),

    ("43", "Créditos", "ACTIVO", None),
    ("4300", "Deudores por ventas (clientes)", "ACTIVO", "43"),
    ("4310", "Documentos a cobrar", "ACTIVO", "43"),
    ("4390", "Anticipos al personal (anticipo de sueldo)", "ACTIVO", "43"),
    ("4700", "IVA crédito fiscal", "ACTIVO", None),
    ("4770", "Retenciones de IVA sufridas", "ACTIVO", None),
    ("4771", "Retenciones de renta sufridas", "ACTIVO", None),
    ("4774", "Anticipos del impuesto a la renta", "ACTIVO", None),

    ("57", "Disponibilidades", "ACTIVO", None),
    ("5700", "Caja", "ACTIVO", "57"),
    ("5720", "Bancos c/c", "ACTIVO", "57"),

    # --- PASIVO ---
    ("40", "Proveedores", "PASIVO", None),
    ("4000", "Proveedores", "PASIVO", "40"),
    ("41", "Acreedores varios", "PASIVO", None),
    ("4100", "Acreedores por servicios", "PASIVO", "41"),
    ("4110", "Documentos a pagar", "PASIVO", "41"),
    ("4650", "Remuneraciones a pagar", "PASIVO", None),
    ("4660", "Retenciones al personal a pagar (embargos, cuotas)", "PASIVO", None),
    ("4750", "IVA débito fiscal", "PASIVO", None),
    ("4751", "Retenciones IRP a pagar", "PASIVO", None),
    ("4752", "Retenciones de IVA a pagar", "PASIVO", None),
    ("4753", "Retenciones de renta a pagar", "PASIVO", None),
    ("4754", "Retención IVA autofactura servicios del exterior a pagar", "PASIVO", None),
    ("4760", "IPS - aportes a pagar", "PASIVO", None),
    ("52", "Deudas financieras a corto plazo", "PASIVO", None),
    ("5200", "Préstamos bancarios a corto plazo", "PASIVO", "52"),
    ("55", "Deudas financieras a largo plazo", "PASIVO", None),
    ("5500", "Préstamos bancarios a largo plazo", "PASIVO", "55"),

    # --- PATRIMONIO ---
    ("10", "Capital", "PATRIMONIO", None),
    ("1000", "Capital", "PATRIMONIO", "10"),
    ("1200", "Resultados acumulados", "PATRIMONIO", None),
    ("1290", "Resultado del ejercicio", "PATRIMONIO", None),

    # --- INGRESOS ---
    ("70", "Ventas", "INGRESO", None),
    ("7000", "Ventas de mercaderías", "INGRESO", "70"),
    ("7050", "Prestación de servicios", "INGRESO", "70"),
    ("7600", "Intereses ganados", "INGRESO", None),
    ("7690", "Otros ingresos", "INGRESO", None),

    # --- GASTOS ---
    ("60", "Compras", "GASTO", None),
    ("6000", "Compras de mercaderías", "GASTO", "60"),
    ("6100", "Costo de mercaderías vendidas", "GASTO", None),
    ("62", "Servicios", "GASTO", None),
    ("6210", "Alquileres", "GASTO", "62"),
    ("6220", "Mantenimiento y reparaciones", "GASTO", "62"),
    ("6230", "Honorarios profesionales", "GASTO", "62"),
    ("6240", "Útiles de oficina y librería", "GASTO", "62"),
    ("6250", "Combustibles y lubricantes", "GASTO", "62"),
    ("6260", "Fletes y transportes", "GASTO", "62"),
    ("6270", "Publicidad y propaganda", "GASTO", "62"),
    ("6280", "Servicios básicos (luz, agua, internet)", "GASTO", "62"),
    ("6290", "Otros servicios", "GASTO", "62"),
    ("64", "Gastos de personal", "GASTO", None),
    ("6400", "Sueldos y jornales", "GASTO", "64"),
    ("6410", "Aguinaldo", "GASTO", "64"),
    ("6420", "Aporte patronal IPS", "GASTO", "64"),
    ("6430", "Vacaciones", "GASTO", "64"),
    ("6440", "Indemnizaciones y preaviso", "GASTO", "64"),
    ("6620", "Intereses y gastos financieros", "GASTO", None),
    ("6800", "Depreciación de bienes de uso", "GASTO", None),
]


# Numeración paraguaya de presentación (clase.grupo.subgrupo.cuenta), la del
# "Manual operativo y contable" del estudio (dic. 2026, RG 49/2014): 1 Activo,
# 2 Pasivo, 3 Patrimonio neto, 4 Ingresos, 5 Costos y gastos; 1.01 corriente,
# 1.02 no corriente; 5.01 costo, 5.02 administración y ventas, 5.03 financieros.
# Donde el manual no tiene una cuenta propia se usa el siguiente número libre del
# mismo grupo. Diferencia elegida: los gastos de personal van en su propio
# subgrupo 5.04 (el manual los pone en 5.02.01-03) para que el árbol de cuentas
# siga ordenado; se cambia con ✎ en el plan de cuentas si el estudio lo prefiere.
CODIGO_PY = {
    # 1 ACTIVO — 1.01 corriente
    "57": "1.01.01", "5700": "1.01.01.001", "5720": "1.01.01.003",
    "43": "1.01.02", "4300": "1.01.02.001", "4310": "1.01.02.003",
    "4700": "1.01.03.001", "4774": "1.01.03.003", "4770": "1.01.03.004",
    "4390": "1.01.03.006", "4771": "1.01.03.008",
    "3": "1.01.04", "3000": "1.01.04.001",
    # 1.02 no corriente
    "2": "1.02", "21": "1.02.01", "2190": "1.02.01.004", "2180": "1.02.01.005",
    "2170": "1.02.01.006", "2800": "1.02.01.099",
    # 2 PASIVO — 2.01 corriente
    "40": "2.01.01", "4000": "2.01.01.001",
    "52": "2.01.02", "5200": "2.01.02.001",
    "4750": "2.01.03.001", "4751": "2.01.03.004", "4752": "2.01.03.006",
    "4753": "2.01.03.007", "4754": "2.01.03.008",
    "4650": "2.01.04.001", "4760": "2.01.04.002", "4660": "2.01.04.005",
    "41": "2.01.05", "4100": "2.01.05.001", "4110": "2.01.05.002",
    # 2.02 no corriente
    "55": "2.02.01", "5500": "2.02.01.001",
    # 3 PATRIMONIO NETO
    "10": "3.01", "1000": "3.01.01", "1200": "3.03.01", "1290": "3.03.02",
    # 4 INGRESOS
    "70": "4.01", "7000": "4.01.01", "7050": "4.01.02",
    "7600": "4.02.01", "7690": "4.02.03",
    # 5 COSTOS Y GASTOS
    "60": "5.01", "6100": "5.01.01", "6000": "5.01.02",
    "62": "5.02", "6230": "5.02.04", "6210": "5.02.05", "6280": "5.02.06",
    "6800": "5.02.07", "6220": "5.02.10", "6240": "5.02.11", "6250": "5.02.12",
    "6260": "5.02.13", "6270": "5.02.14", "6290": "5.02.15",
    "6620": "5.03.01",
    "64": "5.04", "6400": "5.04.01", "6420": "5.04.02", "6410": "5.04.03",
    "6430": "5.04.04", "6440": "5.04.05",
}

# Numeración anterior (v1.101): las bases que la tienen sin cambios a mano pasan
# a la nueva en db.inicializar. Una cuenta con un código cambiado por el usuario
# no figura acá y se respeta.
CODIGO_PY_V1 = {
    "57": "1.1.1", "5700": "1.1.1.01", "5720": "1.1.1.02",
    "43": "1.1.2", "4300": "1.1.2.01", "4310": "1.1.2.02", "4390": "1.1.2.03",
    "4700": "1.1.3.01", "4770": "1.1.3.02", "4771": "1.1.3.03", "4774": "1.1.3.04",
    "3": "1.1.4", "3000": "1.1.4.01",
    "2": "1.2", "21": "1.2.1", "2170": "1.2.1.01", "2180": "1.2.1.02", "2190": "1.2.1.03",
    "2800": "1.2.1.99",
    "40": "2.1.1", "4000": "2.1.1.01",
    "41": "2.1.2", "4100": "2.1.2.01", "4110": "2.1.2.02",
    "4650": "2.1.3.01", "4660": "2.1.3.02", "4760": "2.1.3.03",
    "4750": "2.1.4.01", "4751": "2.1.4.02", "4752": "2.1.4.03", "4753": "2.1.4.04",
    "4754": "2.1.4.05",
    "52": "2.1.5", "5200": "2.1.5.01",
    "55": "2.2.1", "5500": "2.2.1.01",
    "10": "3.1", "1000": "3.1.01", "1200": "3.2.01", "1290": "3.2.02",
    "70": "4.1", "7000": "4.1.01", "7050": "4.1.02", "7600": "4.2.01", "7690": "4.2.02",
    "60": "5.1", "6000": "5.1.01", "6100": "5.1.02",
    "62": "5.2", "6210": "5.2.01", "6220": "5.2.02", "6230": "5.2.03", "6240": "5.2.04",
    "6250": "5.2.05", "6260": "5.2.06", "6270": "5.2.07", "6280": "5.2.08", "6290": "5.2.09",
    "64": "5.3", "6400": "5.3.01", "6410": "5.3.02", "6420": "5.3.03", "6430": "5.3.04",
    "6440": "5.3.05",
    "6620": "5.4.01", "6800": "5.5.01",
}
