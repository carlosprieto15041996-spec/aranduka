"""Plan de cuentas de arranque.

Codificación de estilo PGC (los códigos son solo identificadores internos), con
nomenclatura adaptada a Paraguay (IVA crédito/débito fiscal, IPS, IRP).
Un plan de cuentas con codificación paraguaya propia queda para más adelante.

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
