# Aranduka — Requisitos del sistema

Basado en `sistema contable.docx`. Se distingue entre **imprescindibles** (M — must), **importantes** (S — should) y **deseables** (C — could).

## 1. Registro de transacciones
- **M** Ingreso de ventas, compras, gastos y pagos.
- **M** Asiento contable de partida doble con validación de cuadre.
- **S** Diario automático (plantillas de asiento recurrentes).
- **C** Carga masiva (CSV/Excel). ✅ (`importar` — plan de cuentas, terceros, saldos iniciales, asientos y facturas; plantillas descargables; pestaña Migración)
- **C** Lectura OCR de facturas. ✅ base — `ocr.parsear_texto` (campos de factura PY, RUC emisor y receptor) + extractor conectable (tesseract local o nube); `POST /facturas/ocr` detecta **compra o venta** por el RUC del emisor, identifica el tercero y devuelve un borrador para revisar.
- Carga de facturas con desglose de IVA (10/5/exentas), ítems, timbrado, condición → `facturas.registrar` (pestaña **Facturas**). ✅

## 2. Libro mayor y sublibros
- **M** Libro mayor por cuenta (movimientos + saldo).
- **M** Plan de cuentas jerárquico.
- **S** Sublibros de clientes, proveedores y bancos.
- **S** Trazabilidad para auditoría (quién, cuándo, qué).

## 3. Cuentas por cobrar y por pagar
- **M** Registro de importes pendientes de cobro y de pago.
- **S** Alertas de vencimiento.
- **S** Informe de antigüedad de saldos (aging).

## 4. Conciliación bancaria
- **S** Importación de extractos (CSV). ✅ (con deduplicación por hash; OFX/norma 43 pendientes)
- **S** Emparejamiento automático extracto ↔ apuntes del libro. ✅ (importe con signo + ventana de días; solo concilia 1:1 sin ambigüedad)
- **C** Reglas inteligentes configurables. ✅ (subcadena o regex sobre el concepto, por signo; generan asiento y concilian)

## 5. Nómina y retenciones  (localización: Paraguay)
- **S** Salarios, deducciones, seguridad social, retenciones fiscales. ✅
  - Devengos: salario proporcional, horas extra (50%/100%), comisiones, gratificaciones, bonificación familiar (5% SMN/hijo).
  - IPS: 9% obrero + 16,5% patronal sobre remuneración imponible.
  - IRP: retención mensual **estimada** (Ley 6380/2019, escala 8/9/10%); liquidación real anual — pendiente.
  - Aguinaldo (art. 243 CT): 1/12 de lo devengado en el año.
  - Vacaciones (art. 218): días según antigüedad (12/18/30). ✅ `liquidaciones.registrar_vacaciones`
  - Liquidación final: salario y aguinaldo proporcionales, vacaciones no gozadas, preaviso omitido (art. 87), indemnización 15 días/año (art. 91). ✅ `liquidaciones.calcular_liquidacion`
  - Liquidación anual de IRP (estimación, Ley 6380). ✅ `liquidaciones.liquidacion_irp_anual`
- **S** Cumplimiento normativo local. ✅ parcial — valores legales parametrizados en `parametro`; planilla IPS y libro de sueldos.
- Pendiente: deducciones de IRP con comprobante legal, aportes a AFD/entidades, formularios oficiales (Marangatú/formulario 515, planilla MTESS).

## 5b. Retenciones a terceros (IVA / renta)  ✅
- `retenciones` — sentido PRACTICADA / SUFRIDA, tipo IVA / RENTA; asiento automático; libro por período; integración con cobros/pagos y con el formulario 120.

## Moneda y localización
- **M** Operar en guaraníes (PYG, sin decimales). ✅ (`config` + tabla `parametro`, `moneda_decimales = 0`)
- **M** IVA de Paraguay (10% general / 5%). ✅ base — el desglose de IVA se pasa por documento; falta catálogo de tasas y libro IVA.
- Ampliación a otros países/monedas: fase posterior (plan de cuentas por país, motor de impuestos).

## 6. Inventarios y costeo
- **S** Entradas/salidas de productos y niveles de stock. ✅ (inventario permanente; alerta de stock mínimo; ajustes de recuento)
- **S** Valoración: coste medio ponderado y FIFO. ✅ (promedio móvil; FIFO por lotes con `consumo_lote`; kardex; valoración a fecha)
- **C** LIFO. — no implementado
- **S** Integración con estados financieros. ✅ (asiento automático D 3000 / H 6100 en cada movimiento; `cuadre_contable`)

## 11. Activos fijos y contabilidad analítica  ✅
- Centros de costo por línea de asiento; resultado por centro; movimientos sin centro → "SIN ASIGNAR".
- Bienes de uso: alta, depreciación mensual automática (`depreciar_periodo`) lineal, suma de dígitos o doble saldo decreciente (`metodo`), proyección por método (`cuadro_depreciacion`), baja con resultado, libro de activos. Para el IRE se toma lineal: la diferencia sale en `reconciliacion_fiscal` (DUDOSO: confirmar con contador si la DNIT admite acelerada).
- Centros de costo: imputación desde la factura (las NC/ND heredan el de su factura), presupuesto mensual o anual por centro, comparativo real vs. presupuesto (`centros.comparativo`) y resultado mes a mes (`centros.resultado_mensual`), exportables a Excel.
- Pendiente: métodos acelerados (suma de dígitos), revalúo técnico, componentes, activos intangibles/amortización.

## 7. Informes y cuadros de mando
- **M** Balance de comprobación (sumas y saldos). ✅ (+ exportación a Excel con formato)
- **M** Balance general (situación). ✅ (clasificado corriente / no corriente)
- **M** Estado de resultados (pérdidas y ganancias). ✅ (con subtotales: utilidad bruta, resultado operativo)
- **S** Exportación a Excel de **todos** los libros e informes (14: diario, mayor, sumas y saldos, estados financieros, libro IVA, declaración IVA/Marangatú, cierre mensual, plan de cuentas, libro de sueldos + planilla IPS, libro de bienes de uso, flujo de caja, antigüedad de saldos, valoración de existencias, resultado por centro). ✅ — presentación de papel de trabajo: logo, encabezado centrado, recuadros y fórmulas de Excel reales (subtotales, arrastre de saldos, saldo deudor/acreedor, IVA a pagar, aportes IPS, valor de existencias, etc.).
- **S** Flujo de caja. ✅ (`libros_fiscales.flujo_caja`, método directo por categoría)
- **S** Informes por centro de coste / proyecto / departamento. ✅ (`centros` — centro por línea de asiento, `resultado_por_centro`, `detalle_centro`)
- **C** Dashboards interactivos. ✅ (`/dashboard` + interfaz web con KPIs y gráficos)

## 8. Integraciones y APIs
- **M** API REST propia. ✅ (FastAPI, cobertura de todos los módulos)
- **C** Conectores con bancos, CRM, e-commerce, TPV. ✅ base — bandeja de eventos idempotente + webhook con API key; handler de `venta` (cliente + factura + inventario + cobro + DE) y `pago`. Conectores concretos (Shopify, WooCommerce, TPV X) = adaptadores a construir sobre esta base.
- **C** Facturación electrónica y modelos fiscales locales. ✅ base — SIFEN: CDC de 44 dígitos + XML + transmisor simulado; notas de crédito/débito (05/06) enlazadas; **documentación para Marangatú** (libro ventas/compras + formulario 120, exportable a Excel). Firma del DE con el certificado del emisor, QR definitivo en el KuDE y envío al web service `siRecepDE` (TLS mutuo) ✅. XML según el esquema v150 (factura y NC/ND con factura asociada) ✅. Eventos de cancelación e inutilización enviados a la SET (`siRecepEvento`) ✅. Con la [Guía Técnica SIFEN](guia_sifen_2026.md) del estudio (dic. 2026) se sumó: **autofactura electrónica (04)** con los datos del vendedor (gCamAE); **facturas electrónicas recibidas** (XML del proveedor guardado, CDC verificado, compra sin tipeo, también desde "Cargar por foto"); **un mismo CDC no se carga dos veces** y la glosa del asiento lleva el CDC; **eventos del receptor** (conformidad, disconformidad, desconocimiento); **cancelación solo dentro de las 48 h** de aprobado; aviso si la **inutilización** se informa después del día 15 del mes siguiente; **KuDE** con el CDC en grupos de 4 y la liquidación del IVA; **conciliación con el CSV de Consulta de Comprobantes de Marangatú**. **Pendiente para producción**: prueba contra el ambiente de test de la SET con un certificado real (incluidos la autofactura y los eventos del receptor), nota de remisión (07) y evento de nominación.

## 9. Seguridad y auditoría
- **S** Control de acceso por roles (segregación de funciones: quien registra no autoriza pagos). ✅ (roles ADMIN/CONTADOR/TESORERO/RRHH/AUDITOR; guardia de permisos en la API, opt-in `seguridad_activa`; sesiones con token; contraseñas PBKDF2)
- **M** Log de auditoría de cambios. ✅ (cadena de hash SHA-256 tamper-evident; `verificar_auditoria`; atribución al usuario autenticado)
- **S** Backups automáticos y prueba de restauración. ✅ — SQLite: backup en caliente + gzip + `integrity_check` + restauración con respaldo previo. PostgreSQL: `pg_dump`/`psql` (o las copias automáticas del proveedor en la nube). `scripts/backup_programado.py` para cron / Programador de tareas / contenedor `backup` del compose (retención 30).
- **C** Cifrado en reposo, cumplimiento ISO 27001 / SOC 2 / GDPR-LFPDPPP. — pendiente (nivel de infraestructura/proveedor)

## 10. Cierre contable y libros fiscales  ✅
- Regularización de ingresos/gastos a la cuenta 1290; cierre con traspaso a 1200 y bloqueo del ejercicio.
- Libro IVA compras y ventas (desde facturas y notas); resumen del formulario 120 con desglose por tasa (10 / 5 / exentas).
- **Notas de crédito y débito** (`notas`) enlazadas a la factura y al libro IVA (NC restan, ND suman).
- **Archivo para Marangatú** (`marangatu`): libro ventas/compras en formato RG 90/2021 (texto delimitado por coma/tab, `<RUC>_REG_MMAAAA_XXXXX`), validación previa (RUC/timbrado/número/montos/fechas/duplicados/comprobante asociado de NC-ND) y paquete ZIP con ambos archivos listos para presentar.
- Libro diario formal; flujo de caja (método directo por categoría); exportación a Excel.
- **Retenciones de IVA / renta a terceros** (`retenciones`): PRACTICADA (la empresa es agente de retención y retiene al proveedor al pagarle → cuentas 4752/4753 a pagar) y SUFRIDA (un cliente nos retiene al cobrarnos → 4770/4771 anticipos a favor). Se generan al registrar el cobro/pago (`cartera.aplicar(retencion_iva=…)`) o de forma independiente. Libro de retenciones exportable a Excel; el formulario 120 descuenta las retenciones de IVA sufridas. Tasa configurable (`py_ret_iva_tasa`, `es_agente_retencion`).
- Pendiente: confirmar el layout con la versión vigente del portal, libro mayor oficial paginado, comprobante de retención electrónico (SIFEN), anulación de cobros/pagos.

## Validación normativa (Manual Maestro v3, dic. 2026)
Las reglas fiscales y laborales que estaban "a confirmar" se validaron con el
[Manual Maestro](manual_maestro_2026.md) del estudio y se aplicaron: calendario
(A1–A13: 956 y 948 con el calendario de informativas, IPS por zona patronal,
Libro de Información Laboral del MTESS, actualización del RUC completa, sin
"nómina DNIT"), mora (1,5 % mensual + multa escalonada), retención de INR en
servicios del exterior, base del IVA de importación y depreciación fiscal lineal.
Después se sumaron D1 (código paraguayo 1-Activo … 5-Egresos para cada cuenta,
`plan_base.CODIGO_PY` guardado en `cuenta.codigo_py`, sin cambiar los códigos
internos), D2 (planilla de EEFF del Form. 158, exportación `eeff-form158` →
`<RUC>EF.xlsx`) y D3 (comunicación mensual de salarios del REOP, exportación
`reop-mensual`; control anual del Libro de Información Laboral,
`libro-informacion-laboral`; anexo de egresos del IRP-RSP, `irp-egresos`; las
deducciones del IRP además se
imputan en el registro RG 90/2021 con IMPUTA_IRP-RSP). Los libros diario y
mayor salen foliados (`libro_folio_inicial`) para hojas sueltas rubricadas.

## Principios de gobernanza
- Segregación de funciones por roles.
- Los asientos no se borran: se anulan con asiento inverso.
- Todo cambio queda en el log de auditoría.
- Copias locales de la información crítica además del backup en la nube.

## Plan de implementación
1. Definir requisitos (este documento).
2. Prueba piloto con datos reales.
3. Plan de migración: mapear cuentas, clientes, proveedores y saldos iniciales. ✅ herramienta: pestaña **Importar / Migración** (`contabilidad.importar`).
4. Formación del personal.
5. Política de backups y recuperación.
6. Control de cambios y gobernanza contable.
7. Evaluación de integración bancaria y conciliación automática.
