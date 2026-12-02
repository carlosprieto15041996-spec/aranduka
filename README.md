# Aranduka · Sistema Contable

**Aranduka** ("libro" en guaraní) es un sistema contable modular: núcleo de partida doble en Python, API REST (FastAPI) e interfaz web de una sola página. Base de datos **SQLite** (una PC, cero configuración) o **PostgreSQL** (red local / nube) — las dos gratis; se elige con la variable `DATABASE_URL`.

**Localización actual: Paraguay 🇵🇾** — moneda guaraní (Gs, sin decimales), IVA 10%, nómina según IPS (9% obrero / 16,5% patronal) e IRP (Ley 6380/2019). La configuración vive en la tabla `parametro` y está pensada para generalizarse a otros países más adelante.

Este README explica **qué hace** cada módulo, con ejemplos de uso. Para **cómo está armado** el sistema (multiempresa, el traductor SQLite↔PostgreSQL, permisos, OCR, CI/CD), ver [ARCHITECTURE.md](ARCHITECTURE.md); para **qué hacer ante un incidente en producción**, [RUNBOOK.md](RUNBOOK.md).

## Estado / fases

| Fase | Contenido | Estado |
|------|-----------|--------|
| 1 | Núcleo contable: plan de cuentas, asientos (partida doble), libro mayor, balance de comprobación, balance general, estado de resultados | ✅ implementado |
| 2 | API REST (FastAPI): CRUD de cuentas, asientos y reportes | ✅ base implementada |
| 3 | Cuentas por cobrar / pagar: sublibros de clientes y proveedores, documentos, cobros/pagos parciales, vencimientos y antigüedad de saldos (aging). El asiento contable se genera automáticamente al registrar factura y cobro/pago | ✅ implementado |
| 4 | Conciliación bancaria: importación de extractos CSV (con deduplicación), emparejamiento automático con el libro, reglas para comisiones/intereses y estado de conciliación | ✅ implementado |
| 5 | Inventarios y costeo: inventario permanente, coste medio ponderado móvil y FIFO por lotes, kardex, valoración (incl. a fecha pasada), stock mínimo, ajustes de recuento y cuadre con la contabilidad | ✅ implementado |
| 6 | Nómina y retenciones (Paraguay): empleados, cálculo mensual (salario, horas extra, bonificación familiar, IPS obrero/patronal, retención IRP estimada), aguinaldo, recibo, libro de sueldos, planilla IPS y asiento automático de provisión y pago | ✅ implementado |
| 7 | Interfaz web + cuadro de mando: SPA servida por FastAPI (sin build), dashboard con KPIs y gráficos, libro diario con alta de asientos, cuentas, cartera, inventario, nómina y reportes | ✅ implementado |
| 8 | Integraciones y facturación electrónica: validación de RUC (dígito verificador), documento electrónico SIFEN (CDC de 44 dígitos + XML + transmisor simulado), bandeja de eventos idempotente para e-commerce/TPV con webhook (venta → cliente + factura + inventario + cobro + DE) | ✅ implementado |
| 9 | Seguridad: usuarios y roles con segregación de funciones, sesiones con token, guardia de permisos en la API (opt-in), log de auditoría encadenado por hash (a prueba de manipulación) y copias de seguridad en caliente | ✅ implementado |

| 10 | Cierre contable y libros fiscales (PY): regularización de resultados, cierre de ejercicio (traspaso a resultados acumulados), libro IVA compras/ventas, resumen del formulario 120, libro diario formal y flujo de caja | ✅ implementado |
| 11 | Contabilidad analítica y activos fijos: centros de costo por línea de asiento y por factura, resultado por centro, presupuesto con comparativo real vs. presupuesto y resultado mes a mes; alta de bienes de uso, depreciación mensual automática (lineal, suma de dígitos o doble saldo decreciente), baja con reconocimiento de resultado y libro de activos | ✅ implementado |

**Fases 1–11 completas.** Además: cierre de ejercicio y libros fiscales, vacaciones / liquidación final / IRP anual, centros de costo y activos fijos, interfaz web con login y formularios de alta, empaquetado (`pyproject.toml`, Docker) y copias programadas.

Pendientes conocidos (ver `docs/requisitos.md` y `docs/despliegue.md`): factura electrónica: probarla contra el ambiente de pruebas de la SET con un certificado real (XML v150, firma, QR, envío, consulta por CDC y reintento ya están; autofactura y nota de remisión todavía no se envían); deducciones de IRP con comprobante y formularios oficiales (falta el formato oficial de cada uno).

Ver [docs/requisitos.md](docs/requisitos.md) para el detalle priorizado.

## Requisitos

- Python 3.11+ (probado con 3.14)
- El núcleo (`contabilidad/`) usa solo la librería estándar con SQLite; `psycopg` se instala aparte y solo si se usa PostgreSQL (`pip install ".[postgres]"`).
- La API necesita: `pip install -r requirements.txt` (o `pip install -e ".[dev]"`)

## Instalación y despliegue

```bash
pip install -e ".[dev]"        # instala el paquete + pytest
contable init                  # crea la base de datos y el plan de cuentas
contable demo                  # empresa «Demo SA» con datos de ejemplo (opcional)
contable serve --port 8000     # API + interfaz web
```

Con Docker: `docker compose up -d --build` (datos en un volumen, copia diaria opcional con `--profile backup`). Guía completa en [docs/despliegue.md](docs/despliegue.md).

En una PC del estudio, sin Docker (doble clic, base SQLite propia): ver [docs/local.md](docs/local.md) — `arrancar.bat` / `apagar.bat` / `actualizar.bat` (solo necesitan Python instalado).

Respaldo y restauración de la base: ver [docs/respaldo.md](docs/respaldo.md) (copia diaria automática a un artefacto de GitHub, 90 días).

## Uso rápido

```bash
cd "proyecto contable"

# 1. Crear la base de datos y cargar un plan de cuentas de ejemplo
python -m scripts.init_db

# 2. Crear la empresa «Demo SA» con datos de ejemplo (opcional; en la web
#    aparece en la lista de empresas)
python -m scripts.demo

# 3. Ver reportes por consola (de la empresa demo)
python -m scripts.reportes --empresa demo_sa balance-comprobacion
python -m scripts.reportes --empresa demo_sa balance-general
python -m scripts.reportes --empresa demo_sa estado-resultados
python -m scripts.reportes --empresa demo_sa mayor 5700

# Cuentas por cobrar / pagar
python -m scripts.reportes terceros
python -m scripts.reportes estado-cuenta 1
python -m scripts.reportes pendientes COBRAR
python -m scripts.reportes vencidos COBRAR 7      # vencidos + los que vencen en 7 días
python -m scripts.reportes aging COBRAR

# Conciliación bancaria
python -m scripts.reportes bancos
python -m scripts.reportes sugerencias 1
python -m scripts.reportes conciliacion 1

# Inventario
python -m scripts.reportes existencias
python -m scripts.reportes kardex 1
python -m scripts.reportes stock-minimo

# Nómina
python -m scripts.reportes empleados
python -m scripts.reportes recibo 1
python -m scripts.reportes libro-sueldos 2026-01
python -m scripts.reportes planilla-ips 2026-01
python -m scripts.reportes parametros

# 4. Levantar la API + interfaz web
uvicorn api.main:app --reload
# Interfaz web:  http://127.0.0.1:8000/        (cuadro de mando, diario, cartera, inventario, nómina, reportes)
# API / OpenAPI: http://127.0.0.1:8000/docs
```

## Estructura

```
proyecto contable/
├── contabilidad/        Núcleo (sin dependencias externas)
│   ├── db.py            Conexión (SQLite / PostgreSQL) + esquema + auditoría
│   ├── esquema.sql      DDL
│   ├── cuentas.py       Plan de cuentas
│   ├── asientos.py      Registro de asientos con validación de partida doble
│   ├── reportes.py      Mayor, balances, estado de resultados
│   ├── terceros.py      Sublibros de clientes y proveedores
│   ├── cartera.py       Cuentas por cobrar/pagar: documentos, cobros/pagos, vencimientos, aging
│   ├── bancos.py        Conciliación bancaria: importación de extractos, matching, reglas
│   ├── inventario.py    Inventario permanente: costeo PROMEDIO / FIFO, kardex, valoración
│   ├── nomina.py        Nómina: empleados, cálculo, contabilización, aguinaldo, reportes
│   ├── liquidaciones.py Vacaciones, liquidación final y liquidación anual de IRP
│   ├── paraguay.py      Reglas laborales/fiscales de Paraguay (IPS, IRP, vacaciones, preaviso)
│   ├── config.py        Parámetros del sistema (moneda, país, valores legales)
│   ├── dashboard.py     Indicadores agregados para el cuadro de mando
│   ├── ruc.py           RUC de Paraguay: dígito verificador y validación
│   ├── facturacion_electronica.py  Documento electrónico SIFEN (CDC, XML, transmisor)
│   ├── de_recibidos.py  XML SIFEN recibidos de proveedores: importar, registrar compra, verificar, eventos del receptor
│   ├── integraciones.py Bandeja de eventos de sistemas externos (e-commerce, TPV, CRM)
│   ├── seguridad.py     Usuarios, roles, sesiones y verificación de la auditoría
│   ├── backups.py       Copias de seguridad en caliente (backup / restaurar / verificar)
│   ├── cierre.py        Cierre de ejercicio: regularización y traspaso de resultados
│   ├── libros_fiscales.py  Libro IVA, resumen formulario 120, libro diario, flujo de caja
│   ├── centros.py       Centros de costo: contabilidad analítica por línea de asiento
│   ├── activos.py       Activos fijos: alta, depreciación lineal, baja, libro de activos
│   ├── facturas.py      Carga de facturas de compra y venta (IVA 10/5/exentas, asiento, cartera)
│   ├── notas.py         Notas de crédito y débito (ajustan una factura previa)
│   ├── retenciones.py   Retenciones de IVA / renta a terceros (practicadas y sufridas)
│   ├── marangatu.py     Libro de ventas/compras y formulario 120 para la SET (Marangatú)
│   ├── ocr.py           Lectura de facturas por foto: parser de campos + extractor conectable
│   ├── lote_facturas.py Bandeja de facturas leídas en lote (hasta 50) para revisar antes de registrar
│   ├── export_excel.py  Exportación a Excel (.xlsx): logo, recuadros, fórmulas reales
│   ├── anexos_laboral_irp.py  Libro de Información Laboral (MTESS 462/2026) y anexo de egresos IRP-RSP
│   ├── eeff_form158.py  Planilla <RUC>EF de estados financieros para el Form. 158 (RG 49/14)
│   ├── importar.py      Carga masiva / migración desde CSV o Excel (plan, terceros, saldos, asientos, facturas)
│   └── plan_base.py     Plan de cuentas de arranque (código interno PGC; se muestra con numeración paraguaya del manual del estudio, 1.01.01.001)
├── api/
│   └── main.py          FastAPI (API REST + sirve la interfaz web en /ui)
├── web/
│   └── index.html       Interfaz web (SPA en un archivo, sin dependencias ni build)
├── scripts/             CLI: cli.py, init_db, demo, reportes, backup_programado
├── tests/               Pruebas (pytest)
├── data/                Bases de datos y copias (ignorado en git)
├── Dockerfile · docker-compose.yml · pyproject.toml
└── docs/                requisitos.md · despliegue.md · contable.service
    └── requisitos.md
```

## Contabilidad: reglas del núcleo

- **Partida doble**: todo asiento debe cuadrar (Σ debe = Σ haber) o se rechaza.
- **Naturaleza de las cuentas**: `ACTIVO` y `GASTO` aumentan al debe; `PASIVO`, `PATRIMONIO` e `INGRESO` aumentan al haber.
- **Sin borrado**: los asientos no se eliminan; se anulan con un asiento inverso (`asientos.anular`).
- **Ejercicios**: cada asiento pertenece a un ejercicio contable; el estado de resultados se calcula por ejercicio.

## Cartera: asiento automático

`cartera.registrar_documento(...)` y `cartera.aplicar(...)` generan el asiento por defecto:

| Operación | Debe | Haber |
|-----------|------|-------|
| Factura de venta (COBRAR) | 4300 Clientes (total) | 70xx Ventas (base) + 4750 IVA repercutido (iva) |
| Factura de compra (PAGAR) | 60xx Compras (base) + 4700 IVA soportado (iva) | 4000 Proveedores (total) |
| Cobro de cliente | 572/570 Tesorería | 4300 Clientes |
| Pago a proveedor | 4000 Proveedores | 572/570 Tesorería |

- El desglose se indica con `iva=` (y opcionalmente `base=`); sin IVA, `base = importe`.
- La cuenta de tesorería se elige por el `medio` (`caja`/`efectivo` → 5700; `banco`/`transferencia`/`tarjeta` → 5720) o con `cuenta_tesoreria=`.
- Se puede sobrescribir con `cuenta_resultado=`, `cuenta_iva=`, o desactivar con `generar_asiento=False` / pasar un `asiento_id=` propio.
- Al anular un documento con asiento automático se registra su asiento inverso.

## Conciliación bancaria

```python
from contabilidad import conectar, bancos
con = conectar()
cb = bancos.crear_cuenta_bancaria(con, "Banco principal", "5720", iban="ES76...")

# 1. Importar el extracto (CSV con cabecera; por defecto separador ';' y decimales ',')
bancos.importar_extracto_csv(con, cb, "extracto_enero.csv")
#    columnas por defecto: fecha, importe (negativo = cargo), concepto, referencia, saldo
#    alternativa con columnas separadas: col_cargo="Debe", col_abono="Haber"
#    reimportar el mismo archivo no duplica (hash por línea)

# 2. Emparejar con el libro mayor de la cuenta (mismo importe con signo, fecha ± N días)
bancos.conciliar_automatico(con, cb, dias=4)   # solo los casos 1:1 sin ambigüedad
bancos.sugerencias(con, cb)                     # propuestas para revisar a mano
bancos.conciliar_manual(con, mov_banco_id, movimiento_id)

# 3. Reglas para líneas sin apunte (comisiones, intereses...): generan el asiento y concilian
bancos.crear_regla(con, "COMISION", "6290", signo="-", concepto_asiento="Comisión bancaria")
bancos.crear_regla(con, "re:INTERES|LIQUIDACION", "6620", signo="-")   # 're:' = patrón regex
bancos.aplicar_reglas(con, cb)

# 4. Estado: saldo extracto vs saldo contable + partidas pendientes de cada lado
bancos.estado_conciliacion(con, cb)

# Deshacer (revierte el asiento si lo generó una regla)
bancos.deshacer_conciliacion(con, mov_banco_id)
```

## Inventario y costeo

Inventario **permanente**: cada movimiento actualiza el valor de existencias y genera su asiento.

| Movimiento | Debe | Haber |
|-----------|------|-------|
| Entrada (compra) | 3000 Existencias | 4000 Proveedores / 5720 Banco (`contrapartida=`) |
| Salida (consumo/venta) | 6100 Coste de ventas | 3000 Existencias |
| Ajuste + (sobrante) | 3000 Existencias | 6100 |
| Ajuste − (merma) | 6100 | 3000 Existencias |

```python
from contabilidad import conectar, inventario
con = conectar()
pa = inventario.crear_producto(con, "CAM-AZ", "Camiseta azul", "PROMEDIO", stock_minimo=20)
pb = inventario.crear_producto(con, "PAN-NE", "Pantalón negro", "FIFO")

inventario.entrada(con, pa, "2026-01-05", 100, 4.00, contrapartida="4000")
inventario.entrada(con, pa, "2026-01-25", 100, 6.00)          # coste medio móvil -> 5.00
inventario.salida(con, pa, "2026-02-10", 120)                 # 120 @ 5.00, asiento a 6100
inventario.ajuste(con, pa, "2026-02-28", 78)                  # regulariza a lo contado (merma)

inventario.valoracion(con)                 # existencias valoradas (estado actual)
inventario.valoracion(con, a_fecha="2026-01-31")   # valoración histórica (reproduce movimientos)
inventario.kardex(con, pa)                  # ficha de movimientos con saldo acumulado
inventario.bajo_minimo(con)                # productos por debajo de stock_minimo
inventario.cuadre_contable(con)            # valor del inventario vs saldo de la cuenta 3000
```

- **PROMEDIO**: coste medio ponderado móvil (`stock_valor / stock_cantidad`).
- **FIFO**: consume las capas (`lote`) más antiguas; el coste de la salida es la media de lo consumido. Trazabilidad en `consumo_lote`.
- `generar_asiento=False` registra solo el movimiento de stock.

## Nómina y retenciones (Paraguay)

```python
from contabilidad import conectar, nomina
con = conectar()
emp = nomina.crear_empleado(con, "Juan Giménez", 3_500_000, ci="1234567", hijos=1)

# 1. Calcular la nómina del mes (estado CALCULADA, sin asiento todavía)
nid = nomina.calcular(con, emp, "2026-01", "2026-02-05",
                      {"horas_extra_diurnas": 8, "comisiones": 500_000})
nomina.recibo(con, nid)          # detalle: devengos, deducciones, aporte patronal, líquido

# 2. Contabilizar la provisión  (D 6400 + D 6420  /  H 4760 + H 4751 + H 4390 + H 4650)
nomina.contabilizar(con, nid)

# 3. Pagar el líquido           (D 4650  /  H 5720)
nomina.pagar(con, nid, "2026-02-05")

# Aguinaldo (1/12 de lo devengado en el año, art. 243 CT)
ag = nomina.calcular_aguinaldo(con, emp, 2026, "2026-12-20")
nomina.contabilizar(con, ag)

nomina.libro_sueldos(con, "2026-01")   # planilla de haberes del período
nomina.planilla_ips(con, "2026-01")    # base imponible + aporte obrero 9% + patronal 16,5%
```

Cálculo (`contabilidad.paraguay`):
- **Devengos**: salario proporcional a días, horas extra (+50% diurna / +100% nocturna y feriado), comisiones, gratificaciones, bonificación familiar (5% del salario mínimo por hijo, **no** imponible para IPS).
- **IPS**: 9% obrero (deducción) y 16,5% patronal (coste empresa), sobre la remuneración imponible.
- **IRP**: retención mensual **estimada** (anualiza y aplica la escala 8% / 9% / 10% de la Ley 6380/2019 ÷ 12). Desactivada por defecto — actívese por empleado con `regimen_irp=True`. La liquidación real es anual.
- Valores legales (salario mínimo, tasas) en la tabla `parametro`: `py_salario_minimo`, `py_ips_obrero`, `py_ips_patronal`, `py_jornada_mensual_horas`. Actualízense por decreto/ley con `config.set(con, clave, valor)`.

### Vacaciones, liquidación final e IRP anual

```python
from contabilidad import liquidaciones as liq
liq.registrar_vacaciones(con, empleado_id, "2026-07-07", "2026-07-22", "2026-07-04")
#   días según antigüedad (12 / 18 / 30) · sujeto a IPS · asiento a la cuenta 6430

lid = liq.calcular_liquidacion(con, empleado_id, "2026-09-30", "DESPIDO",
                               preaviso_otorgado=False)      # DESPIDO / RENUNCIA / MUTUO / FIN_CONTRATO
liq.recibo_liquidacion(con, lid)        # salario y aguinaldo proporcionales, vacaciones no gozadas,
liq.contabilizar_liquidacion(con, lid)  # preaviso omitido (art. 87), indemnización 15 días/año (art. 91)

liq.liquidacion_irp_anual(con, empleado_id, 2026, gastos_deducibles=0)
#   renta bruta − IPS − gastos → escala 8/9/10% (Ley 6380) − retenciones = saldo (estimación)
```

CLI: `vacaciones`, `liquidacion`, `irp-anual`.

## Configuración / moneda

```python
from contabilidad import config
config.get(con, "moneda")            # 'PYG'
config.formato(con, 3_508_665)       # '₲ 3.508.665'
config.set(con, "py_salario_minimo", 2_899_048)   # p. ej. al actualizarse por decreto
```

Los importes se guardan como números; la moneda solo afecta al redondeo (`moneda_decimales = 0` para el guaraní) y al formato de presentación. Cambiar de país/moneda de forma completa (plan de cuentas, impuestos) es trabajo de una fase posterior.

## Interfaz web

SPA de un solo archivo (`web/index.html`), sin dependencias ni paso de build; la sirve FastAPI en `/` (redirige a `/ui/`) y consume la propia API REST.

**Diseño**: tema claro profesional, con **barra lateral** que agrupa las secciones (Inicio · Contabilidad · Operaciones · Impuestos · Sistema) e ítem activo con degradado.

- **Pantalla de inicio**: al abrir el sistema aparece una portada con degradado, el nombre de la empresa, el saludo según la hora y un botón "Ingresar al sistema" (una vez por sesión del navegador). Con la seguridad activada, en su lugar aparece la **pantalla de inicio de sesión**.
- **Panel de inicio**: banner de bienvenida con los indicadores clave (tesorería, resultado, por cobrar/pagar), fila de **accesos rápidos** (nuevo asiento, nueva factura, registrar cobro, libro mayor, estados financieros, conciliar banco), tarjetas de resumen y gráficos.
- Barra superior con el título de la pantalla actual y el período. Responsivo: la barra lateral se pliega en pantallas pequeñas.

| Pestaña | Contenido |
|---------|-----------|
| Cuadro de mando | KPIs (tesorería, resultado, por cobrar/pagar, inventario, última nómina) + gráficos de ventas por mes y gastos por cuenta (`GET /dashboard`) |
| Facturas | Carga de facturas de compra y venta: **por foto (OCR)** o a mano; ítems con IVA 10% / 5% / exentas; genera asiento + cuentas por cobrar/pagar + factura electrónica. Listado **ordenado por fecha** (con toggle asc/desc). Incluye **notas de crédito y débito** que ajustan una factura previa |
| Libro diario | Diario en columnas con totales del período; clic → comprobante; formulario de alta con cuadre en vivo y centro de costo |
| Libro mayor | Mayor por cuenta con saldo anterior / período / final, buscador y drill-down al comprobante |
| Plan de cuentas | Árbol de cuentas con numeración paraguaya (1 Activo … 5 Costos y gastos, formato 1.01.01.001 del manual del estudio; editable con ✎) y saldo actual; clic → libro mayor de la cuenta |
| Estados financieros | Sumas y saldos, balance general clasificado y estado de resultados con subtotales; imprimir / exportar CSV |
| Cobrar / Pagar | Documentos pendientes, antigüedad de saldos y formularios de alta (tercero, factura, cobro/pago) |
| Inventario | Valoración de existencias, alerta de stock mínimo y formularios (producto, entrada, salida) |
| Nómina | Empleados, libro de sueldos, planilla IPS y formularios (empleado, calcular nómina) |
| Factura electrónica | Documentos electrónicos emitidos, estado, CDC y descarga de XML |
| Integraciones | Integraciones configuradas y bandeja de eventos recibidos |
| Importar / Migración | Carga masiva desde CSV o Excel: plan de cuentas, clientes/proveedores, saldos iniciales, asientos y facturas, con plantillas descargables |
| Fiscal y cierre | Resumen IVA (formulario 120), libro IVA, flujo de caja y estado de cierre del ejercicio |
| Analítica y activos | Resultado por centro de costo, libro de activos fijos y formularios (centro, alta de activo, depreciar) |
| Auditoría | Verificación de la cadena de hash, usuarios y registro de auditoría |

Todos los importes se muestran en la moneda del sistema (guaraníes, sin decimales).

Con `seguridad_activa = 1`, la interfaz muestra una **pantalla de inicio de sesión**; el token se guarda en el navegador y se envía en cada llamada. El usuario y su rol aparecen en la cabecera, con botón "Salir".

**Presentación contable:**
- **Barra de período global** (ejercicio + rango de fechas) que aplican todos los libros e informes.
- **Libro diario** en formato de columnas (fecha, nº, código, cuenta/concepto, debe, haber) con totales del período; clic en cualquier línea → **comprobante** (voucher) con encabezado, líneas, totales y "registrado por".
- **Libro mayor** por cuenta con saldo anterior, movimientos del período y saldo final; buscador y drill-down al comprobante.
- **Plan de cuentas** en árbol con saldo actual de cada cuenta imputable; clic → libro mayor de esa cuenta.
- **Estados financieros**: balance de sumas y saldos, **balance general clasificado** (activo corriente / no corriente, con subtotales) y **estado de resultados con subtotales** (utilidad bruta, resultado operativo, resultado del ejercicio).
- **EEFF para el Form. 158** (Reportes → ⬇ EEFF para Form. 158): planilla `<RUC sin DV>EF.xlsx` comparativa con el año anterior y con los códigos paraguayos: balance general, estado de resultados, flujo de efectivo (indirecto), variación del patrimonio neto, cuadro de revalúo y depreciación de bienes de uso y notas (las partes que no salen de la contabilidad quedan marcadas "[completar por el contador]"). El modelo oficial de los anexos de la RG 49/14 no se pudo obtener: confirmar con el contador el orden de rubros y si Marangatú pide .xls/.ods.
- **Libro de Información Laboral** (Nómina → ⬇ Libro de Información Laboral): control anual del libro que el MTESS arma en el REOP con la comunicación mensual de salarios (Res. MTESS 462/2026): carátula, detalle por trabajador y mes (días, horas extra, bonificación, vacaciones, aguinaldo, IPS), control de los 12 meses (marca los meses sin liquidar) y altas/bajas.
- **Anexo de egresos del IRP-RSP** (IRP → ⬇ Anexo de egresos): comprobantes de compra del año con una categoría sugerida según los artículos de la RG 69/2020 (salud, educación, vivienda, seguros, movilidad, esparcimiento…), control mínimo del comprobante (art. 27) y resumen por categoría con fórmulas.
- **Números en formato contable**: negativos entre paréntesis y en rojo, cero como "–", alineados a la derecha.
- **Imprimir** (CSS de impresión que oculta la navegación), **Exportar a Excel** y **CSV** en cada informe. El `.xlsx` sale como un papel de trabajo contable: logo en la esquina, encabezado centrado (empresa · informe · período), tablas dentro de un recuadro (bordes), títulos centrados, importes a la derecha (negativos en rojo entre paréntesis) y **fórmulas de Excel reales** en subtotales, totales, saldos con arrastre, saldo deudor/acreedor e IVA a pagar — el archivo recalcula solo.

## Carga de facturas

La pestaña **Facturas** es el punto de entrada de todas las facturas de compra y de venta.

```python
from contabilidad import conectar, terceros, facturas
from contabilidad.facturas import Item
con = conectar()
prov = terceros.crear(con, "PROVEEDOR", "Distribuidora del Este SRL", nif="80098765-4")

fid = facturas.registrar(con, "COMPRA", prov, "002-001-0000050", "2026-01-10", [
    Item("Insumos de librería", 3_300_000, cantidad=1, iva_tasa=0.10),   # precio CON IVA incluido
    Item("Libros (exento)", 200_000, iva_tasa=0),
], timbrado="87654321", condicion="CREDITO", cuenta="6280")
```

Cada factura genera automáticamente:
- el **asiento contable** con el IVA desglosado (10% / 5% / exentas),
- el documento en **cuentas por cobrar / por pagar**,
- el **cobro/pago** si la condición es CONTADO,
- la **factura electrónica** (SIFEN) si es una venta (`emitir_de=True`).

### Notas de crédito y débito

```python
from contabilidad import notas
notas.registrar(con, "NC", "VENTA", cliente_id, "001-001-9000001", "2026-02-18", [
    Item("Devolución de mercadería", 1_100_000, iva_tasa=0.10),
], factura_id=fid, motivo="DEVOLUCION")   # DEVOLUCION / DESCUENTO / BONIFICACION / INTERESES / ANULACION / AJUSTE
```

- **NC** revierte (baja el crédito/deuda y anula venta/gasto + IVA); **ND** agrega.
- Ajusta el saldo del documento de cartera de la factura relacionada.
- No puede superar el total de la factura (para NC).
- Genera el DE tipo 05/06 (SIFEN) si la factura tenía factura electrónica.

Los libros IVA (ventas y compras) y el resumen del formulario 120 se arman a partir de estas facturas y notas — las **ND suman** y las **NC restan**, con el desglose por tasa.

## Declaración de IVA para Marangatú (SET)

```python
from contabilidad import conectar, marangatu
con = conectar()
marangatu.validar(con, "2026-02")             # revisa RUC, timbrado, número, montos, fechas, duplicados
marangatu.libro_ventas(con, "2026-02")
marangatu.libro_compras(con, "2026-02")
marangatu.formulario_120(con, "2026-02", saldo_favor_anterior=0)
marangatu.archivo_ventas(con, "2026-02")      # texto delimitado por coma/tab (RG 90/2021), excluye electrónicos
marangatu.paquete_marangatu(con, "2026-02")   # ZIP: <RUC>_REG_MMAAAA_V0001.txt + _C0001.txt + validacion.txt
```

`libro_ventas`/`libro_compras` son el libro legal (TODO comprobante registrado, incluidos los
electrónicos); `archivo_ventas`/`archivo_compras`/`validar` son específicamente el archivo RG
90/2021 y excluyen lo que Marangatú ya integra solo (comprobantes con documento electrónico
propio, y compras de servicio del exterior sin autoliquidar el IVA).

En la pestaña **Fiscal y cierre**, sección "Declaración de IVA para Marangatú":

- **Validación previa**: antes de generar el archivo revisa que cada comprobante cumpla — RUC con dígito verificador correcto (módulo 11), timbrado de 8 dígitos, número con formato `000-000-0000000`, la suma de columnas = total, IVA 10% coherente con la base, fecha dentro del período, sin duplicados, comprobante asociado presente en NC/ND. Muestra "✓ listo para presentar" o la lista de observaciones a corregir.
- **Archivo de importación** (formato RG 90/2021, Especificación Técnica SET/DNIT jun-2021): texto delimitado por coma (configurable `marangatu_delimitador`, la propia especificación se contradice con su ejemplo en `;`), sin encabezado, importes en guaraníes enteros, fechas `dd/mm/aaaa`, **RUC sin dígito verificador** con su tipo de identificación (Tabla 3), tipo de comprobante (Tabla 4: 109 factura / 110 nota de crédito / 111 nota de débito / 101 autofactura / 107 despacho de importación), condición (1 contado / 2 crédito), moneda extranjera e IMPUTA AL IVA/IRE/IRP-RSP según el régimen del cliente. Las notas van con **importe positivo** y llevan el número/timbrado del comprobante que corrigen — la resta de las NC la hace la liquidación del formulario 120.
- Botones: **"⬇ Paquete SET (ZIP)"** (los dos `.txt` + `validacion.txt`), Ventas `.txt`, Compras `.txt`, y el Excel de tres hojas (Libro Ventas / Libro Compras / Formulario 120).
- El orden exacto de los campos está en `marangatu.CAMPOS_VENTAS` / `CAMPOS_COMPRAS`; si la SET cambia el layout, solo hay que reordenar esa lista.
- API: `GET /marangatu/{AAAA-MM}`, `/marangatu/{p}/validar`, `/marangatu/{p}/archivo/{ventas|compras}`, `/marangatu/{p}/paquete.zip`. CLI: `declaracion-iva AAAA-MM`.

### Lectura por foto (OCR)

`POST /facturas/ocr` recibe la imagen o el PDF de la factura y devuelve un borrador con los datos leídos (RUC del emisor y del receptor, timbrado, número, fecha, gravadas 10/5, exentas, IVA, total).

- **Detecta si es compra o venta** comparando el RUC del emisor con el de la empresa (`fe_ruc`): si el emisor somos nosotros → venta; si no → compra.
- **Identifica el tercero** por RUC (busca el cliente o proveedor ya registrado y lo preselecciona).
- El contador revisa el borrador y confirma; recién ahí se registra la factura.
- **Avisa qué revisar** (`campos.revisar`): RUC o CDC con dígito verificador inválido, fecha futura, o desglose de IVA que no se pudo leer y se supuso al 10%. Si el desglose no cuadra con el total se ajusta respetando las tasas leídas (no pasa una factura al 5% a 10%). Con avisos la confianza queda en 80% como máximo.
- **Fotos en malas condiciones**: la foto se endereza (orientación del celular) y se achica antes de mandarla a la IA. Si la lectura sale dudosa, se vuelve a leer una versión "escaneada" (sin sombras ni arrugas, texto más oscuro) y se queda con la mejor. Si la foto está movida, muy oscura o es chica, lo avisa para que se saque otra.
- **Cuenta sugerida** (`cuenta_sugerida` + `cuenta_motivo`): la última usada con ese tercero; si es nuevo, la que el estudio usó en facturas parecidas de la misma empresa (por las palabras del detalle); después la que eligió la IA del plan de cuentas, el rubro, las reglas por palabra clave y, al final, la cuenta por defecto. La pantalla muestra el porqué.

- **Varias IA gratis en equipo**: Gemini, Groq, OpenRouter y Mistral (cada una con `ARANDUKA_<PROVEEDOR>_API_KEY`, varias claves separadas por coma). La que no tiene cupo se saltea sola; si una lectura sale dudosa, otras dos la leen y se vota campo por campo (`ocr_consenso`). Claude (pago) queda de último respaldo.
- **Hasta 50 fotos, PDF o XML a la vez (bandeja de facturas leídas)**: se suben al servidor y se leen de a 2 en segundo plano (el XML SIFEN, al instante y sin IA). Quedan en la bandeja de Facturas aunque se cierre la pantalla o se recargue. Nada se registra solo: cada una se abre para revisarla y corregirla, y recién al tocar "Registrar factura" pasa a la contabilidad; enseguida se abre la siguiente. Las que no se pudieron leer se reintentan o se descartan (descartar borra también la foto). Módulo: `contabilidad/lote_facturas.py`; rutas `/facturas-lote`.
- Motor local: `pip install ".[ocr]"` + instalar el binario **tesseract** (con el idioma `spa`).
- Motor en la nube (Google Vision, AWS Textract, un modelo de visión): implementar `contabilidad.ocr.Extractor` y registrarlo con `ocr.set_extractor(...)`.
- Sin motor, la imagen igual queda adjunta a la factura y el contador completa los campos a mano.

El parser (`ocr.parsear_texto`) reconoce el formato de las facturas paraguayas y funciona con cualquier fuente de texto.

## Migración / carga masiva

Pestaña **Importar / Migración** — para arrancar con datos existentes o cargar en lote. Cada tipo tiene una plantilla descargable (CSV):

```python
from contabilidad import conectar, importar
con = conectar()
filas = importar.leer_csv(open("plan.csv","rb").read())   # o leer_xlsx(...)
importar.importar_plan_cuentas(con, filas)
importar.importar_terceros(con, filas)                     # clientes y proveedores
importar.importar_asientos(con, filas)                     # varias líneas por 'grupo'
importar.importar_facturas(con, filas)                     # un ítem por fila, agrupadas por 'numero'
importar.importar_saldos_iniciales(con, "2026-01-01", filas)   # asiento de apertura
```

- **Saldos iniciales**: registra el asiento de apertura (`referencia = 'APERTURA'`, uno solo). Si los saldos no cuadran, la diferencia va a `1200` (resultados acumulados).
- Cada función devuelve `{importados, errores: [{fila, error}]}` — las filas con error no detienen el resto.
- Idempotente donde tiene sentido (cuentas y terceros ya existentes se omiten).
- API: `GET /importar/{tipo}/plantilla.csv`, `POST /importar/{tipo}` (CSV o `.xlsx`).

## Facturación electrónica (SIFEN) e integraciones

```python
from contabilidad import conectar, ruc, facturacion_electronica as fe, integraciones
con = conectar()

ruc.es_valido("80017578-6")          # True/False (dígito verificador, módulo 11)
ruc.con_dv("80017578")               # '80017578-6'

# Datos del emisor (una vez) — en la tabla parametro
from contabilidad import config
config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
config.set(con, "fe_razon_social", "COMERCIAL DEMO SA"); config.set(con, "fe_timbrado", "12345678")

# Emitir el DE de una factura de venta (documento de cartera) y transmitirlo
de_id = fe.emitir_desde_documento(con, cartera_documento_id)
fe.transmitir(con, de_id)             # TransmisorSimulado -> APROBADO
fe.kude(con, de_id)                   # datos para la representación gráfica + CDC + URL de consulta
```

- El **CDC** (Código de Control, 44 dígitos) se calcula según el manual técnico de SIFEN: tipo DE + RUC + DV + establecimiento + punto + número + tipo contribuyente + fecha + tipo emisión + código de seguridad + DV del CDC.
- El **XML** generado sigue la estructura de SIFEN (subconjunto representativo).
- `TransmisorSimulado` aprueba localmente y es el que se usa mientras no haya certificado. Con el certificado del emisor en `ARANDUKA_FE_CERT_P12` (ruta al .p12 o base64) y `ARANDUKA_FE_CERT_PASS`, `transmitir` usa `TransmisorSIFEN`: firma el DE (XMLDSig RSA-SHA256 sobre `<DE>`, `firmar`), agrega el QR definitivo (`gCamFuFD`, con el `DigestValue` real) y lo envía a `siRecepDE` con TLS mutuo. `POST /facturacion-electronica/{id}/firmar` firma sin enviar. Cancelar un DE aprobado (`/cancelar`) e inutilizar un rango de números (`/facturacion-electronica/inutilizar`) mandan el evento firmado a `siRecepEvento`; el estado local solo cambia si la SET lo aprueba. El XML sigue el esquema `siRecepDE_v150` (factura y notas de crédito/débito, con la factura asociada); los datos del emisor que pide la SET (dirección, departamento/distrito/ciudad, actividad económica, inicio del timbrado) se cargan en la pantalla Factura electrónica y, con certificado cargado, no se emite un DE si falta alguno. Pendiente: probar contra el ambiente de test de la SET; autofactura (04) y nota de remisión (07) todavía no se envían.
- **Cancelación**: una factura electrónica (01) solo se cancela dentro de las 48 horas desde que la SET la aprobó (`aprobado_en`); después corresponde nota de crédito.
- **KuDE**: leyenda "KuDE de …", subtotales exento/5 %/10 % y liquidación del IVA, CDC impreso en grupos de 4 dígitos y QR.
- **Facturas electrónicas recibidas** (pantalla Factura electrónica → Importar XML): se lee el XML del proveedor, se controla el CDC (módulo 11), que el receptor sea esta empresa y que el CDC no se cargue dos veces; el XML queda guardado en la base (`de_recibido`). Desde ahí se registra la compra sin tipeo, se verifica el CDC en la SET (con certificado) y se envían los eventos del receptor: conformidad, disconformidad y desconocimiento (`siRecepEvento`). Sin certificado los eventos son simulados.
- **Conciliación con Marangatú** (Cierre e impuestos → Conciliar con Marangatú): se sube el CSV de "Consulta de Comprobantes Electrónicos" que se baja de Marangatú (`;`, base gravada sin IVA, fechas DD/MM/AAAA; las columnas se leen por nombre). Aranduka lo cruza con lo registrado por CDC o por número + RUC de la contraparte y muestra qué coincide, qué difiere (total, timbrado, fecha), qué falta en Aranduka, qué electrónico registrado no lista la SET y qué figura cancelado en SIFEN pero sigue registrado. Solo cuenta lo "Aprobado". Las compras faltantes se cargan desde ahí con una línea por tasa de IVA, todas en una transacción (`contabilidad/marangatu_consulta.py`).

### Integraciones (e-commerce, TPV, CRM)

```python
i = integraciones.crear_integracion(con, "tienda-web", "ECOMMERCE", "Tienda Web",
                                    config_json={"emitir_de": True})
# i["api_key"]  ->  se envía en la cabecera X-API-Key del webhook

# El sistema externo registra un evento (idempotente por external_id)
integraciones.registrar_evento(con, "tienda-web", "ORD-1042", "venta", {
    "fecha": "2026-03-02",
    "cliente": {"nombre": "Cliente Online SRL", "ruc": "80090001-7"},
    "items": [{"sku": "CAM-AZ", "cantidad": 5, "precio_unitario": 90000, "iva": 0.10}],
    "pagado": True, "medio_pago": "tarjeta",
})
integraciones.procesar_pendientes(con, "tienda-web")
#  venta  -> busca/crea cliente + documento de cartera (con IVA) + salida de inventario
#            + cobro (si pagado) + factura electrónica (si emitir_de)
#  pago   -> aplica un cobro/pago a un documento existente
```

Webhook: `POST /integraciones/{slug}/webhook` con cabecera `X-API-Key`; el cuerpo `{id, tipo, payload}` se registra y se procesa. Reenviar el mismo `id` no duplica.

## Seguridad, auditoría y copias

### Usuarios y roles (segregación de funciones)

```python
from contabilidad import conectar, seguridad
con = conectar()
seguridad.crear_usuario(con, "admin", "Administrador", "clave-fuerte", rol="ADMIN")
seguridad.crear_usuario(con, "contadora", "Ana Paredes", "clave-fuerte", rol="CONTADOR")
r = seguridad.login(con, "contadora", "clave-fuerte")   # -> {token, expira_en, rol, ...}
```

| Rol | Puede | No puede |
|-----|-------|----------|
| `ADMIN` | todo | — |
| `CONTADOR` | registrar asientos, facturas, inventario; calcular/contabilizar nómina | **aplicar cobros/pagos, pagar nóminas** |
| `TESORERO` | aplicar cobros/pagos, conciliar bancos, pagar nóminas, transmitir DE | **registrar asientos o facturas** |
| `RRHH` | gestionar empleados, calcular/contabilizar nómina | pagar nóminas |
| `AUDITOR` | solo lectura | cualquier modificación |

La guardia de permisos de la API está **desactivada por defecto** (`seguridad_activa = 0`) para no romper flujos existentes. Al activarla (`config.set(con, "seguridad_activa", "1")`), toda petición necesita `Authorization: Bearer <token>` y el rol se comprueba por ruta; las operaciones quedan atribuidas al usuario en la auditoría.

### Log de auditoría a prueba de manipulación

Cada evento (`auditoria`) se encadena con el hash SHA-256 del anterior. Si alguien edita o borra una fila directamente en la base, la cadena se rompe:

```python
seguridad.verificar_auditoria(con)   # {'integra': True/False, 'fila_alterada': id|None, ...}
seguridad.consultar_auditoria(con, entidad="asiento", limite=50)
```

### Copias de seguridad

```python
from contabilidad import backups
backups.crear_backup(etiqueta="cierre-enero")        # backup en caliente (API .backup de SQLite) + gzip + verificación
backups.listar_backups()
backups.verificar("contabilidad-20260131-...db.gz")  # PRAGMA integrity_check
backups.restaurar("contabilidad-20260131-...db.gz", confirmar=True)  # guarda antes la BD actual como -pre-restore
```

CLI: `usuarios`, `crear-usuario`, `roles`, `auditoria`, `verificar-auditoria`, `backups`, `backup`.

## Cierre contable y libros fiscales

```python
from contabilidad import conectar, cierre, libros_fiscales as lf
con = conectar()

cierre.estado_cierre(con, 2026)       # resultado, regularizado?, cerrado?
cierre.regularizar(con, 2026)         # ingresos y gastos del año -> cuenta 1290
cierre.cerrar_ejercicio(con, 2026)    # 1290 -> 1200 (resultados acumulados) + marca cerrado
# cierre.reabrir_ejercicio(con, 2026) # acción administrativa

lf.libro_iva_ventas(con, "2026-01-01", "2026-01-31")
lf.libro_iva_compras(con, "2026-01-01", "2026-01-31")
lf.resumen_iva(con, "2026-01-01", "2026-01-31")   # débito/crédito fiscal, saldo formulario 120
lf.libro_diario(con, "2026-01-01", "2026-12-31")
lf.flujo_caja(con, "2026-01-01", "2026-12-31")    # método directo, por categoría
```

- El IVA se identifica por los apuntes en `4700` (crédito, compras) y `4750` (débito, ventas); la base gravada se deduce del resto del asiento.
- El flujo de caja reparte cada movimiento de tesorería (`57xx`) entre categorías según la contrapartida (cobros de clientes, pagos a proveedores, sueldos, impuestos, inversión, financiación).
- CLI: `cierre`, `regularizar`, `cerrar-ejercicio`, `libro-iva-ventas`, `libro-iva-compras`, `resumen-iva`, `libro-diario`, `flujo-caja`.

## Contabilidad analítica y activos fijos

```python
from contabilidad import conectar, centros, activos
from contabilidad.asientos import Linea, registrar
con = conectar()

# Centros de costo: cada línea de asiento puede llevar un centro
centros.crear(con, "VENTAS", "Departamento comercial")
registrar(con, "2026-01-31", "Alquiler", [
    Linea("6210", debe=2_000_000, centro="VENTAS"),
    Linea("6210", debe=1_000_000, centro="ADMIN"),
    Linea("5720", haber=3_000_000)])
centros.resultado_por_centro(con, "2026-01-01", "2026-12-31")   # P&L por centro (+ "SIN ASIGNAR")
centros.detalle_centro(con, "VENTAS")

# Activos fijos: alta, depreciación lineal, baja
aid = activos.alta_activo(con, "Notebooks", "2026-01-05", 30_000_000, vida_util_meses=36,
                          cuenta_activo="2170", centro_costo="ADMIN",
                          contrapartida="4000", generar_asiento=True)
activos.depreciar_periodo(con, 2026, 1)   # asiento D 6800 / H 2800 por todos los bienes del mes
activos.libro_activos(con)                # valor de origen, depreciación acumulada, valor neto
activos.baja_activo(con, aid, "2026-06-30", valor_venta=18_000_000)   # reconoce resultado de la baja
```

- Nuevas cuentas: `2800` Depreciación acumulada, `2190` Rodados.
- Depreciación lineal: cuota mensual = `(valor - valor_residual) / vida_util_meses`; no se duplica por período ni se deprecia antes del alta o pasada la vida útil.
- CLI: `centros`, `crear-centro`, `resultado-centros`, `activos`, `alta-activo`, `depreciar`, `baja-activo`.
