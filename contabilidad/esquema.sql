-- Esquema del núcleo contable

-- Parámetros de configuración (moneda, país, valores legales...)
CREATE TABLE IF NOT EXISTS parametro (
    clave   TEXT PRIMARY KEY,
    valor   TEXT NOT NULL,
    nota    TEXT
);

CREATE TABLE IF NOT EXISTS ejercicio (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    anio        INTEGER NOT NULL UNIQUE,
    fecha_ini   TEXT NOT NULL,
    fecha_fin   TEXT NOT NULL,
    cerrado     INTEGER NOT NULL DEFAULT 0
);

-- naturaleza: ACTIVO, PASIVO, PATRIMONIO, INGRESO, GASTO
CREATE TABLE IF NOT EXISTS cuenta (
    codigo      TEXT PRIMARY KEY,
    nombre      TEXT NOT NULL,
    naturaleza  TEXT NOT NULL CHECK (naturaleza IN ('ACTIVO','PASIVO','PATRIMONIO','INGRESO','GASTO')),
    codigo_padre TEXT REFERENCES cuenta(codigo),
    imputable   INTEGER NOT NULL DEFAULT 1,   -- 1 = admite asientos, 0 = solo agrupación
    activa      INTEGER NOT NULL DEFAULT 1,
    codigo_py   TEXT                          -- numeración paraguaya que ve el usuario (1.1.1.01)
);

CREATE TABLE IF NOT EXISTS centro_costo (
    codigo  TEXT PRIMARY KEY,
    nombre  TEXT NOT NULL,
    activo  INTEGER NOT NULL DEFAULT 1
);

-- presupuesto mensual por centro de costo (centros.comparativo: real vs. presupuesto)
CREATE TABLE IF NOT EXISTS presupuesto_centro (
    centro    TEXT NOT NULL REFERENCES centro_costo(codigo),
    periodo   TEXT NOT NULL,                 -- 'YYYY-MM'
    ingresos  REAL NOT NULL DEFAULT 0,
    gastos    REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (centro, periodo)
);

CREATE TABLE IF NOT EXISTS asiento (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ejercicio_id INTEGER NOT NULL REFERENCES ejercicio(id),
    fecha        TEXT NOT NULL,
    concepto     TEXT NOT NULL,
    referencia   TEXT,
    anulado      INTEGER NOT NULL DEFAULT 0,
    anula_a      INTEGER REFERENCES asiento(id),
    creado_en    TEXT NOT NULL DEFAULT (datetime('now')),
    creado_por   TEXT NOT NULL DEFAULT 'sistema'
);

CREATE TABLE IF NOT EXISTS movimiento (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    asiento_id   INTEGER NOT NULL REFERENCES asiento(id),
    cuenta       TEXT NOT NULL REFERENCES cuenta(codigo),
    debe         REAL NOT NULL DEFAULT 0,
    haber        REAL NOT NULL DEFAULT 0,
    detalle      TEXT,
    centro_costo TEXT REFERENCES centro_costo(codigo),
    CHECK (debe >= 0 AND haber >= 0),
    CHECK (NOT (debe > 0 AND haber > 0))
);

CREATE INDEX IF NOT EXISTS ix_mov_cuenta  ON movimiento(cuenta);
CREATE INDEX IF NOT EXISTS ix_mov_asiento ON movimiento(asiento_id);
CREATE INDEX IF NOT EXISTS ix_asiento_ej  ON asiento(ejercicio_id);

-- ---------- Terceros y cartera (cuentas por cobrar / por pagar) ----------

-- tipo: CLIENTE, PROVEEDOR
CREATE TABLE IF NOT EXISTS tercero (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo        TEXT NOT NULL CHECK (tipo IN ('CLIENTE','PROVEEDOR')),
    nombre      TEXT NOT NULL,
    nif         TEXT,
    email       TEXT,
    cuenta      TEXT REFERENCES cuenta(codigo),   -- cuenta de control (4300 / 4000)
    cuenta_resultado TEXT,   -- cuenta de ingreso/gasto habitual (sin FK: se agrega por migración)
    es_exterior INTEGER NOT NULL DEFAULT 0,   -- proveedor del exterior (importación / servicio digital)
    dias_pago   INTEGER NOT NULL DEFAULT 30,
    activo      INTEGER NOT NULL DEFAULT 1,
    creado_en   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_tercero_nif ON tercero(tipo, nif) WHERE nif IS NOT NULL;

-- sentido: COBRAR (factura de venta) / PAGAR (factura de compra)
CREATE TABLE IF NOT EXISTS documento (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    tercero_id   INTEGER NOT NULL REFERENCES tercero(id),
    sentido      TEXT NOT NULL CHECK (sentido IN ('COBRAR','PAGAR')),
    numero       TEXT NOT NULL,
    fecha        TEXT NOT NULL,
    vencimiento  TEXT NOT NULL,
    importe      REAL NOT NULL CHECK (importe > 0),
    asiento_id   INTEGER REFERENCES asiento(id),
    asiento_auto INTEGER NOT NULL DEFAULT 0,       -- 1 = asiento generado por el sistema
    estado       TEXT NOT NULL DEFAULT 'PENDIENTE'
                 CHECK (estado IN ('PENDIENTE','PARCIAL','SALDADO','ANULADO')),
    creado_en    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_doc_num ON documento(tercero_id, sentido, numero);
CREATE INDEX IF NOT EXISTS ix_doc_estado ON documento(estado);

CREATE TABLE IF NOT EXISTS aplicacion (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    documento_id INTEGER NOT NULL REFERENCES documento(id),
    fecha        TEXT NOT NULL,
    importe      REAL NOT NULL CHECK (importe > 0),
    medio        TEXT,                              -- caja, banco, compensación...
    asiento_id   INTEGER REFERENCES asiento(id),
    asiento_auto INTEGER NOT NULL DEFAULT 0,
    nota         TEXT,
    creado_en    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_aplic_doc ON aplicacion(documento_id);

-- ---------- Retenciones de IVA / renta a terceros ----------
-- sentido: PRACTICADA (la practicamos al pagar a un proveedor, somos agente de retención)
--          SUFRIDA    (nos la practican al cobrarnos; es un anticipo a favor)
-- tipo: IVA / RENTA
CREATE TABLE IF NOT EXISTS retencion (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sentido       TEXT NOT NULL CHECK (sentido IN ('PRACTICADA','SUFRIDA')),
    tipo          TEXT NOT NULL CHECK (tipo IN ('IVA','RENTA')),
    tercero_id    INTEGER NOT NULL REFERENCES tercero(id),
    factura_id    INTEGER REFERENCES factura(id),
    documento_id  INTEGER REFERENCES documento(id),
    aplicacion_id INTEGER REFERENCES aplicacion(id),
    fecha         TEXT NOT NULL,
    numero        TEXT,
    timbrado      TEXT,
    base          REAL NOT NULL,
    tasa          REAL NOT NULL,
    importe       REAL NOT NULL CHECK (importe > 0),
    asiento_id    INTEGER REFERENCES asiento(id),
    asiento_auto  INTEGER NOT NULL DEFAULT 0,   -- 1 = la retención generó su propio asiento
    estado        TEXT NOT NULL DEFAULT 'REGISTRADA' CHECK (estado IN ('REGISTRADA','ANULADA')),
    creado_en     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_retencion_fecha ON retencion(fecha);
CREATE INDEX IF NOT EXISTS ix_retencion_tercero ON retencion(tercero_id);
-- sin esto, dos numeraciones casi simultáneas (dos usuarios, dos pestañas)
-- pueden calcular el mismo "próximo número" antes de que cualquiera
-- confirme y emitir el mismo comprobante de retención dos veces
CREATE UNIQUE INDEX IF NOT EXISTS ix_retencion_numero ON retencion(numero) WHERE numero IS NOT NULL;

-- Familiares a cargo del contribuyente (para la DDJJ informativa del IRP).
CREATE TABLE IF NOT EXISTS familiar_cargo (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre      TEXT NOT NULL,
    parentesco  TEXT NOT NULL,
    ci          TEXT,
    nacimiento  TEXT,
    desde       TEXT,
    hasta       TEXT
);

-- Liquidación anual del IRE confirmada, un registro por ejercicio: hace
-- falta persistirla (no alcanza con recalcular) porque la pérdida fiscal es
-- arrastrable hasta 5 años (art. 18 Ley 6380/2019, casillas 96/98/101 del
-- Formulario 500) y los ajustes que cargó el contador ese año no se guardan
-- en ningún otro lado.
CREATE TABLE IF NOT EXISTS ire_liquidacion (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    anio                INTEGER NOT NULL UNIQUE,
    utilidad_fiscal     REAL NOT NULL DEFAULT 0,   -- casilla 94 (0 si el ejercicio dio pérdida)
    perdida_fiscal      REAL NOT NULL DEFAULT 0,   -- casilla 92 (0 si el ejercicio dio utilidad)
    perdida_compensada  REAL NOT NULL DEFAULT 0,   -- casilla 100
    perdida_trasladable REAL NOT NULL DEFAULT 0,   -- casilla 101, a favor de los próximos ejercicios
    renta_neta          REAL NOT NULL DEFAULT 0,   -- casilla 103
    impuesto_liquidado  REAL NOT NULL DEFAULT 0,   -- casilla 120
    confirmado_en       TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Anticipos del impuesto a la renta (IRE / IRP) a cuenta del ejercicio.
CREATE TABLE IF NOT EXISTS anticipo (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo         TEXT NOT NULL CHECK (tipo IN ('IRE','IRP')),
    anio         INTEGER NOT NULL,
    numero       INTEGER NOT NULL,          -- 1..N
    monto        REAL NOT NULL,
    vencimiento  TEXT NOT NULL,
    pagado       INTEGER NOT NULL DEFAULT 0,
    fecha_pago   TEXT,
    asiento_id   INTEGER REFERENCES asiento(id),
    UNIQUE (tipo, anio, numero)
);

-- ---------- Conciliación bancaria ----------

CREATE TABLE IF NOT EXISTS cuenta_bancaria (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre      TEXT NOT NULL,
    iban        TEXT,
    cuenta      TEXT NOT NULL REFERENCES cuenta(codigo),   -- cuenta contable (57xx)
    activa      INTEGER NOT NULL DEFAULT 1
);

-- importe: positivo = ingreso (abono), negativo = cargo (adeudo)
CREATE TABLE IF NOT EXISTS movimiento_banco (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    cuenta_bancaria_id  INTEGER NOT NULL REFERENCES cuenta_bancaria(id),
    fecha               TEXT NOT NULL,
    importe             REAL NOT NULL,
    concepto            TEXT NOT NULL,
    referencia          TEXT,
    saldo               REAL,
    hash                TEXT NOT NULL,
    estado              TEXT NOT NULL DEFAULT 'PENDIENTE'
                        CHECK (estado IN ('PENDIENTE','CONCILIADO','IGNORADO')),
    creado_en           TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_movbanco_hash
    ON movimiento_banco(cuenta_bancaria_id, hash);
CREATE INDEX IF NOT EXISTS ix_movbanco_estado ON movimiento_banco(estado);

CREATE TABLE IF NOT EXISTS conciliacion (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    movimiento_banco_id INTEGER NOT NULL REFERENCES movimiento_banco(id),
    movimiento_id       INTEGER REFERENCES movimiento(id),   -- línea contable en la cuenta banco
    asiento_id          INTEGER REFERENCES asiento(id),      -- asiento creado por regla
    metodo              TEXT NOT NULL CHECK (metodo IN ('AUTO','MANUAL','REGLA')),
    fecha               TEXT NOT NULL DEFAULT (datetime('now')),
    usuario             TEXT NOT NULL DEFAULT 'sistema',
    nota                TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_concil_movbanco ON conciliacion(movimiento_banco_id);
CREATE UNIQUE INDEX IF NOT EXISTS ix_concil_mov ON conciliacion(movimiento_id)
    WHERE movimiento_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS regla_conciliacion (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    cuenta_bancaria_id  INTEGER REFERENCES cuenta_bancaria(id),   -- NULL = todas
    patron              TEXT NOT NULL,          -- subcadena en concepto; 're:...' = regex
    signo               TEXT CHECK (signo IN ('+','-')),          -- NULL = cualquiera
    cuenta              TEXT NOT NULL REFERENCES cuenta(codigo),  -- contrapartida del asiento
    concepto_asiento    TEXT,
    prioridad           INTEGER NOT NULL DEFAULT 100,
    activa              INTEGER NOT NULL DEFAULT 1
);

-- ---------- Inventario y costeo ----------

CREATE TABLE IF NOT EXISTS producto (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    sku                TEXT NOT NULL UNIQUE,
    nombre             TEXT NOT NULL,
    metodo             TEXT NOT NULL DEFAULT 'PROMEDIO'
                       CHECK (metodo IN ('PROMEDIO','FIFO')),
    cuenta_existencias TEXT NOT NULL DEFAULT '3000' REFERENCES cuenta(codigo),
    cuenta_coste       TEXT NOT NULL DEFAULT '6100' REFERENCES cuenta(codigo),
    cuenta_ventas      TEXT NOT NULL DEFAULT '7000' REFERENCES cuenta(codigo),
    stock_minimo       REAL NOT NULL DEFAULT 0,
    stock_cantidad     REAL NOT NULL DEFAULT 0,   -- estado actual (running)
    stock_valor        REAL NOT NULL DEFAULT 0,
    activo             INTEGER NOT NULL DEFAULT 1,
    creado_en          TEXT NOT NULL DEFAULT (datetime('now'))
);

-- cantidad y valor SIGNADOS: entrada +, salida -
CREATE TABLE IF NOT EXISTS movimiento_stock (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    producto_id  INTEGER NOT NULL REFERENCES producto(id),
    fecha        TEXT NOT NULL,
    tipo         TEXT NOT NULL CHECK (tipo IN ('ENTRADA','SALIDA','AJUSTE')),
    cantidad     REAL NOT NULL,
    coste_unit   REAL NOT NULL,
    valor        REAL NOT NULL,
    concepto     TEXT,
    referencia   TEXT,
    asiento_id   INTEGER REFERENCES asiento(id),
    asiento_auto INTEGER NOT NULL DEFAULT 0,
    anulado      INTEGER NOT NULL DEFAULT 0,
    creado_en    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_movstock_prod ON movimiento_stock(producto_id);

-- capas FIFO (una por entrada)
CREATE TABLE IF NOT EXISTS lote (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    producto_id        INTEGER NOT NULL REFERENCES producto(id),
    fecha              TEXT NOT NULL,
    cantidad_inicial   REAL NOT NULL,
    cantidad_restante  REAL NOT NULL,
    coste_unit         REAL NOT NULL,
    movimiento_id      INTEGER NOT NULL REFERENCES movimiento_stock(id)
);
CREATE INDEX IF NOT EXISTS ix_lote_prod ON lote(producto_id, id);

CREATE TABLE IF NOT EXISTS consumo_lote (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    movimiento_id INTEGER NOT NULL REFERENCES movimiento_stock(id),  -- la salida
    lote_id       INTEGER NOT NULL REFERENCES lote(id),
    cantidad      REAL NOT NULL,
    coste_unit    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_consumo_mov ON consumo_lote(movimiento_id);

-- ---------- Nómina y retenciones ----------

CREATE TABLE IF NOT EXISTS empleado (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ci            TEXT UNIQUE,
    nombre        TEXT NOT NULL,
    fecha_ingreso TEXT,
    cargo         TEXT,
    salario_base  REAL NOT NULL,           -- mensual, en la moneda del sistema
    hijos         INTEGER NOT NULL DEFAULT 0,
    aporta_ips    INTEGER NOT NULL DEFAULT 1,
    regimen_irp   INTEGER NOT NULL DEFAULT 0,
    forma_pago    TEXT NOT NULL DEFAULT 'transferencia',
    activo        INTEGER NOT NULL DEFAULT 1,
    creado_en     TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS nomina (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    empleado_id       INTEGER NOT NULL REFERENCES empleado(id),
    periodo           TEXT NOT NULL,          -- 'YYYY-MM' o 'YYYY-AGUINALDO'
    fecha_pago        TEXT NOT NULL,
    dias_trabajados   REAL NOT NULL DEFAULT 30,
    total_devengado   REAL NOT NULL DEFAULT 0,
    total_deducciones REAL NOT NULL DEFAULT 0,
    liquido           REAL NOT NULL DEFAULT 0,
    aporte_patronal   REAL NOT NULL DEFAULT 0,
    tipo              TEXT NOT NULL DEFAULT 'MENSUAL'
                      CHECK (tipo IN ('MENSUAL','AGUINALDO')),
    asiento_id        INTEGER REFERENCES asiento(id),
    asiento_pago_id   INTEGER REFERENCES asiento(id),
    estado            TEXT NOT NULL DEFAULT 'CALCULADA'
                      CHECK (estado IN ('CALCULADA','CONTABILIZADA','PAGADA','ANULADA')),
    creado_en         TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_nomina_emp_periodo ON nomina(empleado_id, periodo);

CREATE TABLE IF NOT EXISTS vacaciones (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    empleado_id  INTEGER NOT NULL REFERENCES empleado(id),
    fecha_desde  TEXT NOT NULL,
    fecha_hasta  TEXT NOT NULL,
    fecha_pago   TEXT NOT NULL,
    dias         REAL NOT NULL,
    importe      REAL NOT NULL,
    aporte_obrero   REAL NOT NULL DEFAULT 0,
    aporte_patronal REAL NOT NULL DEFAULT 0,
    liquido      REAL NOT NULL,
    asiento_id   INTEGER REFERENCES asiento(id),
    creado_en    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS liquidacion (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    empleado_id   INTEGER NOT NULL REFERENCES empleado(id),
    fecha_egreso  TEXT NOT NULL,
    motivo        TEXT NOT NULL,
    antiguedad_meses REAL NOT NULL,
    detalle       TEXT NOT NULL,       -- JSON con los conceptos
    total_haberes REAL NOT NULL,
    aporte_obrero REAL NOT NULL DEFAULT 0,
    total_neto    REAL NOT NULL,
    asiento_id    INTEGER REFERENCES asiento(id),
    creado_en     TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS nomina_linea (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    nomina_id  INTEGER NOT NULL REFERENCES nomina(id),
    codigo     TEXT NOT NULL,
    concepto   TEXT NOT NULL,
    tipo       TEXT NOT NULL CHECK (tipo IN ('DEVENGO','DEDUCCION','APORTE_PATRONAL')),
    base       REAL,
    cantidad   REAL,
    importe    REAL NOT NULL,
    cuenta     TEXT REFERENCES cuenta(codigo),
    imponible_ips INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_nomlinea_nom ON nomina_linea(nomina_id);

-- ---------- Facturas (compra y venta) ----------

-- tipo: COMPRA (recibida de un proveedor) / VENTA (emitida a un cliente)
CREATE TABLE IF NOT EXISTS factura (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo          TEXT NOT NULL CHECK (tipo IN ('COMPRA','VENTA')),
    tercero_id    INTEGER NOT NULL REFERENCES tercero(id),
    numero        TEXT NOT NULL,
    timbrado      TEXT,
    fecha         TEXT NOT NULL,
    condicion     TEXT NOT NULL DEFAULT 'CONTADO' CHECK (condicion IN ('CONTADO','CREDITO')),
    gravado_10    REAL NOT NULL DEFAULT 0,
    iva_10        REAL NOT NULL DEFAULT 0,
    gravado_5     REAL NOT NULL DEFAULT 0,
    iva_5         REAL NOT NULL DEFAULT 0,
    exento        REAL NOT NULL DEFAULT 0,
    exportacion   REAL NOT NULL DEFAULT 0,             -- tasa 0%: a diferencia de "exento", preserva el crédito
    subtipo       TEXT NOT NULL DEFAULT 'LOCAL'
                  CHECK (subtipo IN ('LOCAL','IMPORTACION','SERVICIO_EXTERIOR')),
    autoliquidar_iva INTEGER NOT NULL DEFAULT 0,       -- solo relevante para SERVICIO_EXTERIOR (ver facturas.registrar)
    total         REAL NOT NULL DEFAULT 0,
    cuenta        TEXT REFERENCES cuenta(codigo),      -- ingreso (venta) o gasto/existencias (compra)
    documento_id  INTEGER REFERENCES documento(id),    -- efecto en cuentas por cobrar/pagar
    asiento_id    INTEGER REFERENCES asiento(id),
    de_id         INTEGER REFERENCES documento_electronico(id),
    origen        TEXT NOT NULL DEFAULT 'MANUAL' CHECK (origen IN ('MANUAL','OCR','INTEGRACION')),
    imagen        TEXT,
    estado        TEXT NOT NULL DEFAULT 'REGISTRADA' CHECK (estado IN ('REGISTRADA','ANULADA')),
    centro_costo  TEXT REFERENCES centro_costo(codigo),   -- de la línea de ingreso/gasto
    cdc           TEXT,                                   -- CDC si es un comprobante electrónico SIFEN
    creado_en     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_factura_num ON factura(tipo, tercero_id, numero);
CREATE INDEX IF NOT EXISTS ix_factura_fecha ON factura(fecha);

-- bandeja de revisión: facturas leídas (foto/PDF/XML) que esperan que el
-- contador las revise y las registre (contabilidad/borradores.py)
CREATE TABLE IF NOT EXISTS borrador_factura (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    archivo      TEXT,                          -- nombre del archivo subido
    imagen       TEXT,                          -- adjunto guardado (foto/PDF/XML)
    tipo         TEXT,                          -- COMPRA / VENTA detectado
    ruc_tercero  TEXT,
    numero       TEXT,
    fecha        TEXT,
    total        REAL NOT NULL DEFAULT 0,
    confianza    REAL NOT NULL DEFAULT 0,
    motor        TEXT,
    aviso        TEXT,
    lectura      TEXT NOT NULL,                 -- respuesta completa de la lectura (JSON)
    estado       TEXT NOT NULL DEFAULT 'PENDIENTE'
                 CHECK (estado IN ('PENDIENTE','REGISTRADA','DESCARTADA')),
    factura_id   INTEGER REFERENCES factura(id),
    creado_en    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS factura_item (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    factura_id     INTEGER NOT NULL REFERENCES factura(id),
    descripcion    TEXT NOT NULL,
    cantidad       REAL NOT NULL DEFAULT 1,
    precio_unitario REAL NOT NULL,
    iva_tasa       REAL NOT NULL DEFAULT 0.10,   -- 0.10 / 0.05 / 0
    afectacion_iva TEXT CHECK (afectacion_iva IS NULL
                    OR afectacion_iva IN ('GRAVADA','EXENTA','EXPORTACION')),
    importe        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_facitem ON factura_item(factura_id);

-- ---------- Notas de crédito y débito ----------

-- clase: NC (nota de crédito) / ND (nota de débito)
-- tipo: VENTA (emitida a un cliente) / COMPRA (recibida de un proveedor)
CREATE TABLE IF NOT EXISTS nota (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    clase         TEXT NOT NULL CHECK (clase IN ('NC','ND')),
    tipo          TEXT NOT NULL CHECK (tipo IN ('COMPRA','VENTA')),
    tercero_id    INTEGER NOT NULL REFERENCES tercero(id),
    factura_id    INTEGER REFERENCES factura(id),
    numero        TEXT NOT NULL,
    timbrado      TEXT,
    fecha         TEXT NOT NULL,
    motivo        TEXT NOT NULL DEFAULT 'AJUSTE',
    gravado_10    REAL NOT NULL DEFAULT 0,
    iva_10        REAL NOT NULL DEFAULT 0,
    gravado_5     REAL NOT NULL DEFAULT 0,
    iva_5         REAL NOT NULL DEFAULT 0,
    exento        REAL NOT NULL DEFAULT 0,
    exportacion   REAL NOT NULL DEFAULT 0,
    total         REAL NOT NULL DEFAULT 0,
    documento_id  INTEGER REFERENCES documento(id),
    asiento_id    INTEGER REFERENCES asiento(id),
    de_id         INTEGER REFERENCES documento_electronico(id),
    estado        TEXT NOT NULL DEFAULT 'REGISTRADA' CHECK (estado IN ('REGISTRADA','ANULADA')),
    creado_en     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_nota_num ON nota(clase, tipo, tercero_id, numero);
CREATE INDEX IF NOT EXISTS ix_nota_fecha ON nota(fecha);

CREATE TABLE IF NOT EXISTS nota_item (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    nota_id         INTEGER NOT NULL REFERENCES nota(id),
    descripcion     TEXT NOT NULL,
    cantidad        REAL NOT NULL DEFAULT 1,
    precio_unitario REAL NOT NULL,
    iva_tasa        REAL NOT NULL DEFAULT 0.10,
    afectacion_iva  TEXT CHECK (afectacion_iva IS NULL
                     OR afectacion_iva IN ('GRAVADA','EXENTA','EXPORTACION')),
    importe         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_notaitem ON nota_item(nota_id);

-- Detalle de despacho de importación (satélite 1-a-1 de una factura subtipo='IMPORTACION'):
-- el IVA de una importación se paga en la Aduana, no lo factura el proveedor exterior.
CREATE TABLE IF NOT EXISTS despacho_importacion (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    factura_id         INTEGER NOT NULL REFERENCES factura(id),
    numero_di          TEXT NOT NULL,
    fecha_despacho     TEXT NOT NULL,
    aduana             TEXT,
    moneda_origen      TEXT NOT NULL DEFAULT 'USD',
    tipo_cambio        REAL,
    valor_cif          REAL NOT NULL DEFAULT 0,
    aranceles          REAL NOT NULL DEFAULT 0,
    tasas_aduaneras    REAL NOT NULL DEFAULT 0,
    base_imponible_iva REAL NOT NULL DEFAULT 0,
    iva_tasa           REAL NOT NULL DEFAULT 0.10,
    iva_pagado         REAL NOT NULL DEFAULT 0,   -- = crédito fiscal a tomar (entra por factura.iva_10/iva_5)
    creado_en          TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_despacho_factura ON despacho_importacion(factura_id);
CREATE INDEX IF NOT EXISTS ix_despacho_numero ON despacho_importacion(numero_di);

-- Estado de cada período de IVA (arrastre de saldo a favor): se escribe al "confirmar"
-- un período; el siguiente lee su saldo a favor de acá en vez de pedirlo a mano.
CREATE TABLE IF NOT EXISTS declaracion_iva (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    periodo                     TEXT NOT NULL UNIQUE,        -- 'AAAA-MM'
    debito_fiscal               REAL NOT NULL,
    credito_fiscal              REAL NOT NULL,               -- crudo, antes del prorrateo
    credito_fiscal_deducible    REAL NOT NULL,               -- después del prorrateo
    retenciones_iva_sufridas    REAL NOT NULL DEFAULT 0,
    saldo_favor_anterior        REAL NOT NULL DEFAULT 0,
    saldo_favor_anterior_origen TEXT NOT NULL DEFAULT 'CONFIRMADO',
    iva_a_pagar                 REAL NOT NULL DEFAULT 0,
    saldo_a_favor               REAL NOT NULL DEFAULT 0,
    resultado                   TEXT NOT NULL CHECK (resultado IN ('A PAGAR','SALDO A FAVOR','SIN SALDO')),
    confirmado                  INTEGER NOT NULL DEFAULT 1,
    confirmado_en               TEXT NOT NULL DEFAULT (datetime('now')),
    confirmado_por              TEXT,
    actualizado_en              TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_declaracion_iva_periodo ON declaracion_iva(periodo);

-- Historial append-only de confirmaciones/reaperturas (auditoría de la declaración de IVA).
CREATE TABLE IF NOT EXISTS declaracion_iva_historial (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    periodo                  TEXT NOT NULL,
    accion                   TEXT NOT NULL CHECK (accion IN ('CONFIRMADA','RECONFIRMADA','REABIERTA')),
    debito_fiscal            REAL NOT NULL,
    credito_fiscal           REAL NOT NULL,
    credito_fiscal_deducible REAL NOT NULL,
    saldo_favor_anterior     REAL NOT NULL DEFAULT 0,
    iva_a_pagar              REAL NOT NULL DEFAULT 0,
    saldo_a_favor            REAL NOT NULL DEFAULT 0,
    usuario                  TEXT,
    creado_en                TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_decl_hist_periodo ON declaracion_iva_historial(periodo);

-- ---------- Facturación electrónica (SIFEN - Paraguay) ----------

-- tipo_de: 01 factura, 04 autofactura, 05 nota de crédito, 06 nota de débito, 07 nota de remisión
CREATE TABLE IF NOT EXISTS documento_electronico (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo_de              TEXT NOT NULL DEFAULT '01',
    cartera_documento_id INTEGER REFERENCES documento(id),
    establecimiento      TEXT NOT NULL,
    punto                TEXT NOT NULL,
    numero               TEXT NOT NULL,
    timbrado             TEXT NOT NULL,
    fecha_emision        TEXT NOT NULL,
    ruc_receptor         TEXT,
    nombre_receptor      TEXT,
    total                REAL NOT NULL,
    codigo_seguridad     TEXT NOT NULL,
    cdc                  TEXT NOT NULL UNIQUE,
    xml                  TEXT NOT NULL,
    estado               TEXT NOT NULL DEFAULT 'GENERADO'
                         CHECK (estado IN ('GENERADO','FIRMADO','APROBADO','RECHAZADO','CANCELADO','INUTILIZADO')),
    respuesta            TEXT,
    aprobado_en          TEXT,                 -- cuándo lo aprobó la SET (plazo de cancelación)
    creado_en            TEXT NOT NULL DEFAULT (datetime('now'))
);
-- eventos SIFEN enviados (cancelación, inutilización, conformidad, …): XML,
-- código de respuesta (0600 = registrado) y protocolo de autorización (dProtAut)
CREATE TABLE IF NOT EXISTS evento_sifen (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo        TEXT NOT NULL,
    referencia  TEXT,                      -- CDC del documento o rango inutilizado
    xml         TEXT NOT NULL,
    estado      TEXT,
    codigo      TEXT,
    protocolo   TEXT,
    respuesta   TEXT,
    creado_en   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_de_numero
    ON documento_electronico(tipo_de, establecimiento, punto, numero);

-- Documentos electrónicos RECIBIDOS de proveedores: el XML aprobado es el
-- comprobante legal (se conserva 5 años); ver contabilidad/de_recibidos.py
CREATE TABLE IF NOT EXISTS de_recibido (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    cdc            TEXT NOT NULL UNIQUE,
    tipo_de        TEXT NOT NULL,
    timbrado       TEXT,
    numero         TEXT,
    fecha_emision  TEXT,
    ruc_emisor     TEXT,
    dv_emisor      TEXT,
    nombre_emisor  TEXT,
    ruc_receptor   TEXT,
    total          REAL NOT NULL DEFAULT 0,
    iva5           REAL NOT NULL DEFAULT 0,
    iva10          REAL NOT NULL DEFAULT 0,
    xml            TEXT NOT NULL,
    estado_sifen   TEXT NOT NULL DEFAULT 'SIN_VERIFICAR'
                   CHECK (estado_sifen IN ('SIN_VERIFICAR','APROBADO','NO_ENCONTRADO')),
    evento         TEXT CHECK (evento IS NULL OR evento IN ('CONFORMIDAD','DISCONFORMIDAD','DESCONOCIMIENTO')),
    evento_motivo  TEXT,
    factura_id     INTEGER REFERENCES factura(id),
    creado_en      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------- Integraciones (e-commerce, TPV, CRM, bancos) ----------

CREATE TABLE IF NOT EXISTS integracion (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    slug      TEXT NOT NULL UNIQUE,
    tipo      TEXT NOT NULL CHECK (tipo IN ('ECOMMERCE','TPV','CRM','BANCO','OTRO')),
    nombre    TEXT NOT NULL,
    api_key   TEXT NOT NULL,
    config    TEXT NOT NULL DEFAULT '{}',
    activa    INTEGER NOT NULL DEFAULT 1,
    creado_en TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS evento_integracion (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    integracion_id INTEGER NOT NULL REFERENCES integracion(id),
    external_id   TEXT NOT NULL,
    tipo_evento   TEXT NOT NULL,
    payload       TEXT NOT NULL,
    estado        TEXT NOT NULL DEFAULT 'PENDIENTE'
                  CHECK (estado IN ('PENDIENTE','PROCESADO','ERROR','IGNORADO')),
    resultado     TEXT,
    recibido_en   TEXT NOT NULL DEFAULT (datetime('now')),
    procesado_en  TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_evento_ext
    ON evento_integracion(integracion_id, external_id);
CREATE INDEX IF NOT EXISTS ix_evento_estado ON evento_integracion(estado);

-- ---------- Activos fijos (bienes de uso) y depreciación ----------

CREATE TABLE IF NOT EXISTS activo_fijo (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre            TEXT NOT NULL,
    categoria         TEXT,
    fecha_alta        TEXT NOT NULL,
    valor_alta        REAL NOT NULL CHECK (valor_alta > 0),
    valor_residual    REAL NOT NULL DEFAULT 0,
    vida_util_meses   INTEGER NOT NULL CHECK (vida_util_meses > 0),
    metodo            TEXT NOT NULL DEFAULT 'LINEAL' CHECK (metodo IN ('LINEAL')),   -- en desuso: ver metodo_depreciacion
    metodo_depreciacion TEXT NOT NULL DEFAULT 'LINEAL'
                      CHECK (metodo_depreciacion IN ('LINEAL','SALDO_DECRECIENTE','SUMA_DIGITOS')),
    cuenta_activo     TEXT NOT NULL REFERENCES cuenta(codigo),
    cuenta_dep_acum   TEXT NOT NULL REFERENCES cuenta(codigo),
    cuenta_gasto      TEXT NOT NULL REFERENCES cuenta(codigo),
    centro_costo      TEXT REFERENCES centro_costo(codigo),
    estado            TEXT NOT NULL DEFAULT 'ALTA' CHECK (estado IN ('ALTA','BAJA')),
    fecha_baja        TEXT,
    vida_util_fiscal_meses INTEGER,   -- si difiere de vida_util_meses (tabla de SET); ver reconciliacion_fiscal()
    creado_en         TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS depreciacion (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    activo_fijo_id INTEGER NOT NULL REFERENCES activo_fijo(id),
    periodo        TEXT NOT NULL,          -- 'YYYY-MM'
    importe        REAL NOT NULL,
    acumulado      REAL NOT NULL,
    asiento_id     INTEGER REFERENCES asiento(id),
    creado_en      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_dep_activo_periodo ON depreciacion(activo_fijo_id, periodo);

-- ---------- Multiempresa: directorio de empresas del estudio contable ----------
-- Solo se usa en la base de CONTROL. Cada empresa tiene su propia base de datos con
-- todo el esquema; aquí solo vive el listado.
CREATE TABLE IF NOT EXISTS empresa (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    slug          TEXT NOT NULL UNIQUE,        -- identificador para el nombre de la base
    nombre        TEXT NOT NULL,
    ruc           TEXT,
    dv            INTEGER,                     -- dígito verificador del RUC
    tipo_persona  TEXT DEFAULT 'juridica',     -- 'fisica' | 'juridica'
    regimen_iva   TEXT DEFAULT 'general',      -- 'general' | 'simplificado' | 'ninguno'
    regimen_renta TEXT DEFAULT 'ire_general',  -- ire_general | ire_simple | resimple | irp | ninguno
    mes_cierre    INTEGER DEFAULT 12,          -- mes de cierre del ejercicio (1-12)
    actividad     TEXT,                        -- actividad económica principal
    email         TEXT,
    telefono      TEXT,
    notas         TEXT,
    -- ficha fiscal: de estos campos + regimen_iva/regimen_renta/mes_cierre se
    -- deriva el calendario de obligaciones del cliente (contabilidad/vencimientos.py)
    es_agente_retencion   INTEGER NOT NULL DEFAULT 0,  -- designado agente de retención (F122/F525)
    es_agente_percepcion  INTEGER NOT NULL DEFAULT 0,
    es_agente_informacion INTEGER NOT NULL DEFAULT 0,  -- obligado a DJ informativas (955/956, nómina)
    tiene_empleados       INTEGER NOT NULL DEFAULT 0,  -- IPS / MTESS / nómina DNIT
    exenta_anticipo_ire   INTEGER NOT NULL DEFAULT 0,  -- promedio de IRE ≤ tope: sin anticipos
    inicio_actividades    TEXT,                        -- fecha ISO de inicio de actividades
    obligaciones_ruc      TEXT,                        -- texto libre: lo que muestra el RUC en Marangatú
    ips_zona              TEXT,                        -- zona/código de planilla IPS: fija el día de vto.
    activa        INTEGER NOT NULL DEFAULT 1,
    creado_en     TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Asignación de usuarios del estudio a cada cliente. El ADMIN ve todo;
-- los demás solo ven los clientes en los que están asignados.
-- encargado = 1 marca al contador responsable principal (uno por cliente).
CREATE TABLE IF NOT EXISTS empresa_usuario (
    empresa_slug  TEXT NOT NULL,
    usuario       TEXT NOT NULL,
    encargado     INTEGER NOT NULL DEFAULT 0,
    creado_en     TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (empresa_slug, usuario)
);
CREATE INDEX IF NOT EXISTS ix_emp_usuario ON empresa_usuario(usuario);

-- ---------- Seguridad: usuarios, roles y sesiones ----------
-- Padrón RUC (DNIT): caché local para autocompletar razón social al tipear un RUC.
-- Vive en la base de CONTROL (lo comparte todo el estudio).
CREATE TABLE IF NOT EXISTS padron_ruc (
    ruc         TEXT PRIMARY KEY,          -- número sin DV
    dv          INTEGER,
    nombre      TEXT,
    estado      TEXT,                      -- ACTIVO / SUSPENSION / CANCELADO / ...
    fuente      TEXT,                      -- 'padron' | 'online' | 'manual'
    actualizado TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_padron_nombre ON padron_ruc (nombre);

-- Honorarios del estudio: lo que el contador le factura a cada cliente por el
-- servicio contable. Vive en la base de CONTROL.
CREATE TABLE IF NOT EXISTS honorario_plan (
    empresa_slug TEXT PRIMARY KEY,
    monto        REAL NOT NULL DEFAULT 0,
    moneda       TEXT NOT NULL DEFAULT 'PYG',
    actualizado  TEXT NOT NULL DEFAULT (datetime('now'))
);
-- Checklist mensual del estudio: qué falta hacer de cada cliente cada mes.
CREATE TABLE IF NOT EXISTS tarea_mes (
    empresa_slug TEXT NOT NULL,
    periodo      TEXT NOT NULL,             -- AAAA-MM
    clave        TEXT NOT NULL,             -- ventas / compras / banco / iva / nomina / honorario / cierre
    hecho        INTEGER NOT NULL DEFAULT 0,
    hecho_en     TEXT,
    nota         TEXT,
    PRIMARY KEY (empresa_slug, periodo, clave)
);

CREATE TABLE IF NOT EXISTS honorario (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_slug  TEXT NOT NULL,
    periodo       TEXT NOT NULL,             -- AAAA-MM
    concepto      TEXT NOT NULL DEFAULT 'Honorarios contables',
    monto         REAL NOT NULL,
    moneda        TEXT NOT NULL DEFAULT 'PYG',
    emitido       INTEGER NOT NULL DEFAULT 0,
    fecha_emision TEXT,
    numero        TEXT,
    pagado        INTEGER NOT NULL DEFAULT 0,
    fecha_pago    TEXT,
    notas         TEXT,
    monto_cobrado REAL,          -- neto realmente depositado (si el cliente retuvo IVA/Renta); NULL = igual a `monto`
    creado_en     TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (empresa_slug, periodo)
);

-- En modo multiempresa, usuario/sesion viven en la base de CONTROL (un solo login
-- para todo el estudio); la auditoría es por empresa.

CREATE TABLE IF NOT EXISTS usuario (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario       TEXT NOT NULL UNIQUE,
    nombre        TEXT NOT NULL,
    email         TEXT,
    rol           TEXT NOT NULL DEFAULT 'AUDITOR',
    clave_hash    TEXT NOT NULL,
    activo        INTEGER NOT NULL DEFAULT 1,
    creado_en     TEXT NOT NULL DEFAULT (datetime('now')),
    ultimo_acceso TEXT,
    totp_secret   TEXT,                    -- clave TOTP; NULL hasta que se confirma el 2do factor
    totp_activo   INTEGER NOT NULL DEFAULT 0,
    totp_ultimo_paso INTEGER               -- último paso TOTP aceptado: un código no se acepta dos veces
);

CREATE TABLE IF NOT EXISTS sesion (
    token       TEXT PRIMARY KEY,
    usuario_id  INTEGER NOT NULL REFERENCES usuario(id),
    creado_en   TEXT NOT NULL DEFAULT (datetime('now')),
    expira_en   TEXT NOT NULL,
    revocada    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_sesion_usuario ON sesion(usuario_id);

CREATE TABLE IF NOT EXISTS auditoria (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL DEFAULT (datetime('now')),
    usuario       TEXT NOT NULL DEFAULT 'sistema',
    accion        TEXT NOT NULL,
    entidad       TEXT NOT NULL,
    entidad_id    TEXT,
    detalle       TEXT,
    hash_anterior TEXT,
    hash          TEXT
);
CREATE INDEX IF NOT EXISTS ix_auditoria_entidad ON auditoria(entidad, entidad_id);

-- ---------- Calendario de vencimientos del estudio ----------
-- Estado de cada obligación de cada cliente, por período. Vive en la base de
-- CONTROL (como tarea_mes / honorario). `obligacion` es la clave del catálogo
-- de contabilidad/vencimientos.py: TEXT libre, sin FK ni CHECK (igual que
-- tarea_mes.clave), así agregar o renombrar una obligación no pide migración.
CREATE TABLE IF NOT EXISTS presentacion (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_slug     TEXT NOT NULL,
    obligacion       TEXT NOT NULL,
    periodo          TEXT NOT NULL,          -- 'AAAA-MM' | 'AAAA-Tn' | 'AAAA'
    vence            TEXT,                   -- fecha ISO ya trasladada a día hábil (caché)
    presentado       INTEGER NOT NULL DEFAULT 0,
    presentado_en    TEXT,
    acuse            TEXT,                   -- nro de acuse / comprobante de recepción Marangatú
    monto_declarado  REAL,                   -- impuesto determinado / saldo de la DJ
    pagado           INTEGER NOT NULL DEFAULT 0,
    pagado_en        TEXT,
    boleta           TEXT,                   -- nro de boleta de pago
    monto_pagado     REAL,
    no_aplica        INTEGER NOT NULL DEFAULT 0,
    responsable      TEXT,                   -- usuario del estudio; NULL = encargado del cliente
    nota             TEXT,
    actualizado_en   TEXT NOT NULL DEFAULT (datetime('now')),
    actualizado_por  TEXT NOT NULL DEFAULT 'sistema',
    UNIQUE (empresa_slug, obligacion, periodo)
);
CREATE INDEX IF NOT EXISTS ix_presentacion_periodo ON presentacion(periodo);
CREATE INDEX IF NOT EXISTS ix_presentacion_emp ON presentacion(empresa_slug, periodo);

-- Feriados nacionales de Paraguay: SOLO excepciones (asuetos decretados, o
-- marcar laborable=1 un feriado que este año se corrió de fecha). Los fijos y
-- la Semana Santa se calculan en contabilidad/feriados.py.
CREATE TABLE IF NOT EXISTS feriado (
    fecha      TEXT PRIMARY KEY,             -- 'AAAA-MM-DD'
    nombre     TEXT NOT NULL,
    laborable  INTEGER NOT NULL DEFAULT 0,   -- 1 = ese día NO es feriado (anula el calculado)
    fuente     TEXT NOT NULL DEFAULT 'manual',  -- 'ley' | 'decreto' | 'manual'
    creado_en  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Fotos y PDF de facturas subidos por OCR. Van en la base de la empresa (no en
-- disco): el disco del contenedor se borra en cada deploy y no entra al backup.
CREATE TABLE IF NOT EXISTS adjunto (
    nombre     TEXT PRIMARY KEY,             -- aleatorio, p. ej. 'f-3k9...e.jpg'
    tipo       TEXT NOT NULL,                -- image/jpeg | image/png | application/pdf
    datos      BLOB NOT NULL,
    creado_en  TEXT NOT NULL DEFAULT (datetime('now'))
);
