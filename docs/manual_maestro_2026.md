<!-- Copia en Markdown del Manual Maestro v3 provisto por el estudio (diciembre 2026).
     Las reglas de la Parte I están aplicadas en el código (ver el PR que lo agregó). -->

SISTEMA CONTABLE ARANDUKA — VERSIÓN 1.98.3
Manual Maestro de Validación Fiscal, Normativas, Sistemas del Gobierno y Gestión Contable-Administrativa en Paraguay

Fecha de revisión: Diciembre 2026 | Jurisdicción: República del Paraguay (DNIT, MEF, MTESS, IPS, DNCP, BCP, SEPRELAD, CCP)

> Estructura Completa del Manual Maestro (4 Partes)  
> • Parte I: Validación técnica y normativa de las reglas fiscales, contables y laborales pendientes de confirmación en el código del sistema Aranduka (v1.98.3).  
> • Parte II: Compendio normativo vigente de la Contaduría Pública, Auditoría, Derecho Societario, Laboral, Previsional y Prevención de Lavado de Activos en Paraguay.  
> • Parte III: Arquitectura, flujo operativo y funcionamiento detallado de los sistemas de contaduría y administración financiera del Gobierno (SIAF, SIARE, SICO, SIPP, SITE, SIGADE, SINARH, DNCP).  
> • Parte IV: Áreas técnicas y operativas de Contabilidad y Administración Empresarial (Costos e Inventarios, Contabilidades Especializadas, Regímenes Fiscales Especiales, Finanzas Corporativas, Control Interno/Auditoría y Gestión del Talento Humano).

PARTE I. VALIDACIÓN DE REGLAS DEL SISTEMA ARANDUKA

A. Calendario de Vencimientos y Obligaciones Periódicas

| # | Obligación | Supuesto Actual | Regla Oficial Validada | Base Legal |
|---|---|---|---|---|
| A1 | Registro mensual de comprobantes (Obligación 955) | Supuesto: Vence +2 meses, día perpetuo +1 (0→8 … 9→26). Aplica a agentes de información. | ✅ CORRECTO. Vence en el mes subsiguiente (+2 meses), según el calendario perpetuo de declaraciones informativas (+1 día respecto al perpetuo general: 0→8, 1→10, 2→12, 3→14, 4→16, 5→18, 6→20, 7→22, 8→24, 9→26). Si cae inhábil, pasa al siguiente día hábil. | RG SET N° 90/2021, RG SET N° 132/2023 y RG DNIT N° 12/2024. |
| A2 | Registro anual de comprobantes (Obligación 956) | Supuesto: Vence 2 meses después del cierre. Aplica a agentes sin IVA. | ✅ CORRECTO EN EL MES. Vence en febrero (2º mes posterior al cierre de diciembre), en el día del calendario perpetuo de declaraciones informativas (0→8 … 9→26). Aplica a contribuyentes de IRP-RSP y obligados sin IVA General (IRE SIMPLE con IVA va por 955 mensual). Es obligatorio confirmar incluso sin movimiento. | RG SET N° 90/2021, RG SET N° 132/2023 y Calendario DNIT. |
| A3 | Anticipos de IRE (Régimen General) | Supuesto: 4 cuotas trimestrales (mayo, julio, setiembre y noviembre para cierre diciembre), día perpetuo. | ✅ CORRECTO. Son 4 cuotas equivalentes al 25% cada una del impuesto liquidado en el ejercicio anterior (siempre que supere 10 millones de guaraníes), con vencimiento en el 5º, 7º, 9º y 11º mes posterior al cierre, en el día del calendario perpetuo (0→7 … 9→25). | Ley N° 6380/2019 (Art. 23) y Decreto N° 3182/2019. |
| A4 | IRE SIMPLE (Form. 501) y sus Anticipos | Supuesto: Vence 4 meses después del cierre. | ❌ CORRECCIÓN: Vence en el 3er mes posterior al cierre (marzo para cierre diciembre), según el calendario perpetuo (0→7 … 9→25). Además, se deben programar 4 cuotas de anticipos (25% c/u) con vencimiento en el 4º, 6º, 8º y 10º mes posterior al cierre (abril, junio, agosto y octubre) en el día del calendario perpetuo. | Ley N° 6380/2019 (Art. 26) y Decreto N° 3182/2019. |
| A5 | RESIMPLE: cuota trimestral | Supuesto: Trimestral, día del calendario perpetuo. | ✅ CORRECTO. Se abona trimestralmente en los meses de marzo, junio, setiembre y diciembre (según los ingresos brutos del ejercicio anterior), en el día del calendario perpetuo según terminación del RUC. | Ley N° 6380/2019 (Art. 27) y Decreto N° 3182/2019. |
| A6 | RESIMPLE: DJ anual (Form. 502) | Supuesto: Vence 2 meses después del cierre. | ✅ CORRECTO. Vence en febrero (2º mes posterior al cierre de diciembre), en el día del calendario perpetuo. | Ley N° 6380/2019 (Art. 27) y Decreto N° 3182/2019. |
| A7 | Estados Financieros (Obligación 948) | Supuesto: Vence 4 meses después del cierre. Aplica a personas jurídicas en IRE General o IRE SIMPLE. | ⚠️ AJUSTE DE DÍA Y ALCANCE: Vence en el 4º mes posterior al cierre (abril), pero aplicando el calendario de declaraciones informativas (día perpetuo + 1: 0→8 … 9→26). Aplica únicamente a contribuyentes de IRE Régimen General que cumplan los requisitos reglamentarios (no aplica a IRE SIMPLE). Suele prorrogarse anualmente por RG (ej. RG DNIT N° 50/2026). | RG SET N° 38/2020 y RG DNIT N° 50/2026. |
| A8 | IRP Ganancias de Capital (Form. 516) | Supuesto: Vence 3 meses después del cierre, como el Form. 515. | ✅ CORRECTO. Tanto el Form. 515 (IRP-RSP) como el Form. 516 (IRP-RGC) vencen en marzo (3er mes posterior al cierre), en el día del calendario perpetuo. | Ley N° 6380/2019 (Art. 68) y Decreto N° 3184/2019. |
| A9 | Nómina de personal (DNIT) | Supuesto: Anual, 3 meses después del cierre. | ❌ NO EXISTE COMO OBLIGACIÓN PERIÓDICA ANTE LA DNIT. El reporte de personal dependiente se realiza mensualmente en el REOP del MTESS y en el REI del IPS. Ante la DNIT no se presenta nómina salarial. | Normativa DNIT / MTESS. |
| A10 | IPS aporte obrero-patronal | Supuesto: Mensual, día 20 del mes siguiente. Se presenta sin movimiento. | ❌ CORRECCIÓN: El vencimiento varía según la Zona / Código de Planilla asignado al número patronal:<br>• Seguro Doméstico: día 10<br>• Zona 0001 y 0002: día 11<br>• Zona 0051 a 9999 y Cód. 01/02 (Agro): día 14<br>• Zona 0006, 0007 y 0008: día 17<br>• Zona 0003, 0004 y 0005: día 20<br>Se presenta mensualmente mientras haya asegurados activos; si no hay empleados, debe comunicarse la inactividad/baja patronal. | Resolución C.A. IPS N° 018-001/2020. |
| A11 | MTESS (Sistema REOP) | Supuesto: Mensual, día 15 del mes siguiente. | ❌ CORRECCIÓN: Conforme a la Resolución MTESS N° 462/2026 (que sustituye las antiguas planillas anuales), el sistema REOP genera el Libro de Información Laboral a partir de la comunicación mensual de liquidación de salarios, la cual debe confirmarse mes a mes (requisito para el Certificado Laboral desde el 01/06/2026) o consolidarse anualmente hasta el último día hábil de marzo del año siguiente. | Resolución MTESS N° 462/2026 y Decreto N° 1989/2024. |
| A12 | Actualización anual de datos del RUC | Supuesto: Mes según última cifra del RUC (conocidos: 1→nov, 2→dic, 3→mar). | ✅ TABLA COMPLETA SEGÚN TERMINACIÓN DEL RUC:<br>• 3 → Marzo<br>• 4 → Abril<br>• 5 → Mayo<br>• 6 → Junio<br>• 7 → Julio<br>• 8 → Agosto<br>• 9 → Setiembre<br>• 0 → Octubre<br>• 1 → Noviembre<br>• 2 → Diciembre | RG SET N° 79/2021, Art. 10. |
| A13 | Retención de IDU (Form. 526) | Supuesto: Día 13 del mes siguiente, solo cuando se distribuyen utilidades. | ✅ CORRECTO. La retención se genera en la fecha de puesta a disposición o pago de dividendos/utilidades; los comprobantes virtuales se confirman hasta el día 12 y el pago vence el día 13 del mes siguiente. | Ley N° 6380/2019 (Art. 40) y Decreto N° 3110/2019. |

B. Impuestos, Retenciones y Cálculos Contables-Fiscales

| # | Tema | Supuesto Actual | Regla Oficial Validada | Base Legal |
|---|---|---|---|---|
| B1 | Retención mensual de IRP en sueldos | Desactivada por defecto; pregunta si el empleador debe retener IRP. | ✅ MANTENER DESACTIVADA. La Ley 6380/2019 eliminó las retenciones mensuales a cuenta de IRP sobre salarios en relación de dependencia. Cada empleado liquida y presenta su propia declaración anual (Form. 515) si supera el rango no incidido (Gs. 80.000.000 anuales). | Ley N° 6380/2019 (Arts. 62–66) y Decreto N° 3184/2019. |
| B2 | Tasa de mora e interés en anticipos | Supuesto: 1% mensual sobre cuotas vencidas. | ❌ CORRECCIÓN: No es 1%. El atraso genera dos cargos acumulados sobre el tributo impago:<br>1. Interés resarcitorio: 1,5% mensual calculado día por día (0,05% diario).<br>2. Multa por mora escalonada:<br>   • Hasta 1 mes de atraso: 4%<br>   • Más de 1 a 2 meses: 6%<br>   • Más de 2 a 3 meses: 8%<br>   • Más de 3 a 4 meses: 10%<br>   • Más de 4 meses: 12% (o 14% según resolución vigente). | Ley N° 125/1991 (Art. 171) y Decreto N° 6905/2005. |
| B3 | INR sobre servicios del exterior | Retiene IVA (RG 76/2020) pero no INR cuando no pasa por banco/procesadora. | ❌ CORRECCIÓN (SÍ CORRESPONDE RETENER INR): Cuando un contribuyente de IRE paga servicios prestados desde el exterior aprovechados en Paraguay y no interviene un banco o procesadora como agente de percepción, el pagador local actúa como Agente de Retención del INR (Form. 525, obl. 725). Tasa: 15% sobre renta neta presunta (30% para servicios digitales/generales = 4,5% efectivo; 100% para otros servicios sin presunción reducida = 15% efectivo). | Ley N° 6380/2019 (Arts. 73, 75, 77) y Decreto N° 3181/2019 (mod. Decreto N° 6515/2021). |
| B4 | Depreciación fiscal para el IRE | Admite métodos acelerados contablemente, pero calcula lineal para el IRE. | ✅ CORRECTO. La DNIT no admite métodos acelerados (ni suma de dígitos ni doble saldo decreciente) para el cálculo del IRE. Fiscalmente solo es deducible la depreciación lineal aplicando los años de vida útil y porcentajes de valor residual tabulados en el reglamento. La diferencia contable constituye un ajuste fiscal no deducible. | Ley N° 6380/2019 (Art. 11 y Art. 15 num. 15) y Decreto N° 3182/2019 (mod. Decreto N° 6105/2021). |
| B5 | Base imponible del IVA en importación | Controla base × tasa; pregunta composición exacta de la base. | ✅ COMPOSICIÓN EXACTA: Valor en Aduana (CIF) + Arancel Aduanero + Otros tributos que graven la operación antes del retiro de la mercadería (ISC, tasa de valoración aduanera, etc.), excluido el propio IVA. Para importadores casuales no inscriptos como habituales, la base imponible se incrementa en un 30%. | Ley N° 6380/2019, Art. 85 num. 7. |

C. Archivos para Marangatú (RG 90/2021) y D. Plan de Cuentas / Reportes

| # | Tema | Supuesto Actual | Regla Oficial Validada | Base Legal |
|---|---|---|---|---|
| C1 | Proveedor del exterior en compras (101/107) | Usa tipo de identificación 17 ('Identificación tributaria'). | ✅ CORRECTO. Según los instructivos técnicos de la RG 90/2021, en registros de Compras (Tipo 2) para Despachos de Importación (107) o comprobantes del exterior (101), se consigna el código 17 junto con el identificador fiscal extranjero (Tax ID, CNPJ, CUIT, etc.). | RG SET N° 90/2021 e Instructivo Técnico. |
| C2 | Cliente mixto (múltiples regímenes) | Asume IVA general + IRE general si no hay ficha; pregunta cómo marcar. | ✅ REGLA DE IMPUTACIÓN: En el registro de ventas de la RG 90/2021, el vendedor no marca los regímenes del cliente, sino la imputación de sus propias obligaciones (IMPUTA_IVA, IMPUTA_IRE, IMPUTA_IRP_RSP). Si el cliente tiene RUC, se identifica con código 11 (RUC) sin importar cuántos regímenes tenga activos. | RG SET N° 90/2021 (Especificación Técnica). |
| D1 | Numeración del plan de cuentas | Usa plan español (57, 40, 70, 10). | ❌ RECOMENDACIÓN DE CAMBIO: Los estudios contables en Paraguay emplean la estructura decimal estándar:<br>• 1. Activo<br>• 2. Pasivo<br>• 3. Patrimonio Neto<br>• 4. Ingresos (Resultados Positivos)<br>• 5. Egresos / Costos y Gastos (Resultados Negativos)<br>Se recomienda migrar a esta estructura para compatibilidad con auditoría y anexos de la DNIT. | Práctica contable local y Anexos DNIT. |
| D2 | Formato de Estados Financieros | Pregunta si la DNIT exige un formato específico. | ✅ SÍ, EXIGE FORMATO ESTRICTO. Los obligados (obl. 948) presentan el Form. 158 adjuntando una planilla (.xls / .ods nombrada <RUC_sin_DV>EF) conforme a la RG 49/2014 (Balance General, Estado de Resultados, Flujo de Efectivo, Variación del Patrimonio Neto y Cuadro de Revalúo/Depreciación) más las Notas a los EEFF (incluyendo el detalle de utilidades y reservas exigido por la RG DNIT N° 49/2026). | RG SET N° 49/2014 y RG DNIT N° 49/2026. |
| D3 | Modelos oficiales faltantes (IRP y MTESS) | Requiere estructura para deducciones IRP (515) y planilla MTESS. | ✅ REFERENCIAS OFICIALES: Para IRP-RSP (Form. 515) y clasificación de ingresos/egresos deducibles, aplicar los anexos de la RG SET N° 69/2020 integrados al registro RG 90/2021. Para el MTESS, implementar el esquema de comunicación mensual de liquidación de salarios y Libro de Información Laboral del sistema REOP establecido en la Resolución MTESS N° 462/2026. | RG SET N° 69/2020 y Resolución MTESS N° 462/2026. |

PARTE II. COMPENDIO DE NORMATIVAS DE CONTADURÍA Y ADMINISTRACIÓN EN PARAGUAY

El ejercicio de la Contaduría Pública, la Auditoría y la Administración de Empresas en la República del Paraguay se encuentra regulado por un ecosistema normativo compuesto por leyes nacionales, decretos reglamentarios, resoluciones administrativas de entes supervisores y normas técnicas profesionales.

1. Normativa Tributaria y Aduanera (DNIT — Ex SET y Ex DNA)

| Norma | Denominación | Alcance Contable y Administrativo |
|---|---|---|
| Ley N° 6380/2019 | De Modernización y Simplificación del Sistema Tributario Nacional | Cuerpo legal tributario principal. Establece el IRE (General, SIMPLE y RESIMPLE), IDU, IRP (Rentas del Servicio Personal y Rentas y Ganancias de Capital), INR, IVA e ISC. |
| Ley N° 125/1991 | Nuevo Régimen Tributario (Libro V vigente) | Regula las disposiciones generales de administración tributaria: prescripción, infracciones (mora, contravención, omisión de pago, defraudación), fiscalización, determinación y recursos administrativos. |
| Ley N° 7143/2023 | Creación de la Dirección Nacional de Ingresos Tributarios (DNIT) | Fusiona la Subsecretaría de Estado de Tributación (SET) y la Dirección Nacional de Aduanas (DNA) en un ente autárquico único. |
| Ley N° 2422/2004 | Código Aduanero del Paraguay | Regula el tráfico internacional de mercaderías, regímenes aduaneros, valoración en aduana, despacho de importación/exportación y faltas aduaneras. |
| Decretos Reglamentarios de la Ley 6380/2019 | Decretos N° 3107/2019 (IVA), N° 3109/2019 (ISC), N° 3110/2019 (IDU), N° 3181/2019 (INR), N° 3182/2019 (IRE) y N° 3184/2019 (IRP) | Reglamentan la liquidación, deducibilidad, vida útil de activos fijos, renta neta presunta, retenciones y exoneraciones de cada impuesto. |
| RG SET N° 90/2021 y RG SET N° 132/2023 | Registro Electrónico de Comprobantes (Sistema Marangatú) | Establece la obligatoriedad y especificaciones técnicas de carga mensual (obl. 955) y anual (obl. 956) de comprobantes de ingresos y egresos. |
| Decreto N° 7795/2017 y RG SET N° 23/2019 | Sistema Integrado de Facturación Electrónica Nacional (SIFEN - KuDE) | Regula la emisión, validación y conservación de Documentos Tributarios Electrónicos (Factura Electrónica, Autofactura, Nota de Crédito/Débito, Nota de Remisión). |
| RG SET N° 49/2014, RG SET N° 38/2020 y RG DNIT N° 49/2026 | Estados Financieros e Informe de Auditoría Externa Impositiva (AEI) | Define la estructura obligatoria de los Estados Financieros (Form. 158), notas aclaratorias sobre utilidades/reservas y la obligación de AEI para contribuyentes con facturación anual igual o superior al umbral vigente (ajustable por IPC). |
| RG SET N° 79/2021 | Actualización y Gestión del Registro Único de Contribuyentes (RUC) | Regula inscripción, actualización anual obligatoria según terminación de RUC, suspensión temporal y cancelación. |
| Ley N° 60/90, Ley N° 1064/97 y Ley N° 523/95 | Regímenes de Incentivos Fiscales (Inversiones, Maquila y Zonas Francas) | Establecen exoneraciones arancelarias y tributarias para inversión de capital, industria maquiladora de exportación (tributo único del 1%) y usuarios de zonas francas. |

2. Normativa Contable, de Auditoría y Ejercicio Profesional

| Norma / Ente | Denominación | Alcance Contable y Administrativo |
|---|---|---|
| Resolución Técnica N° 1 / 2018 (CCP) | Adopción de las Normas Internacionales de Información Financiera (NIIF / IFRS) | Emitida por el Consejo de Contadores Públicos del Paraguay (CCP). Establece las NIIF Completas y la NIIF para las PYMES como marco de referencia técnico para la preparación de estados financieros. |
| Normas Internacionales de Auditoría (NIA / ISA) | Estándares de Auditoría y Aseguramiento (IAASB / IFAC) | Adoptadas en Paraguay por el CCP y exigidas por la DNIT (RG 30/2019 y modificatorias) para la emisión de dictámenes de Auditoría Externa Impositiva y financiera. |
| Código de Ética Profesional (IFAC / CCP) | Ética para Profesionales de la Contabilidad | Regula la independencia, integridad, objetividad, competencia profesional y confidencialidad de contadores y auditores en el país. |
| Resolución CNB / Superintendencia de Bancos | Plan de Cuentas y Normas Contables Bancarias y Financieras | Normativa prudencial emitida por el Banco Central del Paraguay (BCP) aplicable a bancos, financieras, casas de cambio y entidades supervisadas. |
| Resoluciones SIS (Superintendencia de Seguros) | Plan de Cuentas y Reservas Técnicas de Aseguradoras | Normas contables específicas para compañías de seguros y reaseguros supervisadas por el BCP. |
| Marco Normativo INCOOP | Plan de Cuentas y Normas Contables para Cooperativas | Resoluciones del Instituto Nacional de Cooperativismo (INCOOP) que regulan la contabilidad, previsión de incobrables y balances sociales de cooperativas. |

3. Normativa Societaria, Comercial y de Gobernanza Corporativa

| Norma | Denominación | Alcance Contable y Administrativo |
|---|---|---|
| Ley N° 1183/1985 (Libro III) | Código Civil Paraguayo — De los Contratos y Sociedades | Regula la constitución, administración, asambleas, distribución de utilidades, reservas legales (5% hasta alcanzar el 20% del capital suscripto) y disolución de Sociedades Anónimas (S.A.) y Sociedades de Responsabilidad Limitada (S.R.L.). |
| Ley N° 1034/1983 | Ley del Comerciante | Establece las obligaciones de todo comerciante: matriculación, teneduría de libros de comercio obligatorios (Diario e Inventario) y conservación de documentación respaldatoria por 5 años. |
| Ley N° 3228/2007 y Resolución DGPEJBF | Rubricación de Libros Contables y Societarios / Uso de Hojas Sueltas | Regula la rubricación de libros físicos y la autorización para el empleo de medios mecánicos/computarizados (hojas continuas/sueltas) ante la Dirección General de Personas y Estructuras Jurídicas y Beneficiarios Finales. |
| Ley N° 6480/2020 y Decreto N° 3998/2020 | Creación de las Empresas por Acciones Simplificadas (EAS) | Permite la constitución societaria digital ágil (unipersonal o pluripersonal) mediante el sistema SUACE, con capital flexible y simplificación administrativa. |
| Ley N° 5895/2017 y Ley N° 6399/2019 | Transparencia Societaria y Canje de Acciones al Portador a Nominativas | Obliga a que todas las acciones de sociedades constituidas en Paraguay sean nominativas y exige la comunicación electrónica de accionistas. |
| Ley N° 6446/2019 y Decreto N° 3241/2020 | Registro Administrativo de Personas y Estructuras Jurídicas y Beneficiarios Finales | Obliga a todas las personas jurídicas a informar y mantener actualizado ante el Ministerio de Economía y Finanzas (DGPEJBF) quiénes son sus beneficiarios finales (participación ≥ 10% o control efectivo). |
| Ley N° 5810/2017 | Ley de Mercado de Valores (Superintendencia de Valores - BCP) | Regula a las Sociedades Anónimas Emisoras (SAE) y Emisoras de Capital Abierto (SAECA), exigiendo estados financieros trimestrales auditados y gobierno corporativo. |
| Ley N° 4868/2013 y Ley N° 1334/1998 | Comercio Electrónico y Defensa del Consumidor (SEDECO) | Regula la contratación digital, validez de firma electrónica/digital (Ley N° 4017/2010 y Ley N° 6822/2021) y exhibición de precios/condiciones al consumidor. |

4. Normativa Laboral y de Seguridad Social (MTESS e IPS)

| Norma | Denominación | Alcance Contable y Administrativo |
|---|---|---|
| Ley N° 213/1993 (mod. Ley N° 496/1995) | Código del Trabajo del Paraguay | Regula contratos individuales y colectivos, jornada laboral (48 hs diurnas / 42 hs nocturnas), salario mínimo legal, horas extras (50% diurnas, 100% nocturnas/feriados), vacaciones progresivas, aguinaldo (1/12 anual), preaviso e indemnización por despido. |
| Decreto N° 1989/2024 y Res. MTESS N° 462/2026 | Registro Obrero Patronal (REOP) y Libro de Información Laboral | Establece la inscripción patronal electrónica, la comunicación mensual obligatoria de liquidación de salarios, movimientos de personal y la generación digital del Libro de Información Laboral. |
| Ley N° 5407/2015 | Del Trabajo Doméstico | Equipara el salario mínimo y derechos laborales/previsionales (IPS, aguinaldo, vacaciones) de los trabajadores domésticos al régimen general. |
| Ley N° 6339/2019 | Regulación del Empleo a Tiempo Parcial | Permite contrataciones de 16 a 32 horas semanales con aporte proporcional al IPS (y complemento patronal al fondo de salud si no alcanza el mínimo). |
| Ley N° 6524/2020 / Ley N° 6738/2021 | Modalidad de Teletrabajo | Regula los derechos, desconexión digital, provisión de herramientas y cobertura de riesgos laborales en el trabajo remoto. |
| Decreto-Ley N° 1860/1950 (mod. Ley N° 98/1992) | Carta Orgánica del Instituto de Previsión Social (IPS) | Establece la obligatoriedad del seguro social para todo trabajador dependiente. Tasas generales: 9% aporte obrero + 16,5% aporte patronal (total 25,5% sobre remuneración imponible). |
| Resolución C.A. IPS N° 018-001/2020 | Sistema REI y Calendario de Vencimientos Patronales IPS | Regula el Registro Electrónico de Información (REI), comunicaciones de entrada/salida, reposos y fechas de vencimiento según zona/código patronal. |
| Ley N° 5804/2017 y Decreto N° 14390/1992 | Sistema Nacional de Prevención de Riesgos Laborales y Salud Ocupacional | Exige políticas de seguridad e higiene ocupacional, comisiones internas de prevención de accidentes y exámenes médicos ocupacionales. |

5. Prevención de Lavado de Activos (SEPRELAD), Regulación Municipal y Administrativa

| Norma | Denominación | Alcance Contable y Administrativo |
|---|---|---|
| Ley N° 1015/1997 (mod. Ley N° 3783/2009 y Ley N° 6497/2019) | Prevención y Represión de Actos Ilícitos Destinados a la Legitimación de Dinero o Bienes | Define los Sujetos Obligados (bancos, financieras, inmobiliarias, automotoras, remesadoras, organizaciones sin fines de lucro, etc.) y exige políticas de Debida Diligencia del Cliente (DDC) y reporte de operaciones sospechosas (ROS). |
| Resolución SEPRELAD N° 218/2011 y Resoluciones Sectoriales | Regulación ALA/CFT para Contadores, Auditores y Sujetos Obligados | Establece las obligaciones de debida diligencia, conservación de registros por 5 años y reporte cuando profesionales contables realicen operaciones específicas por cuenta de clientes. |
| Ley N° 3966/2010 | Ley Orgánica Municipal | Regula las competencias tributarias municipales: Patente Comercial/Industrial (calculada sobre el activo según balance), Impuesto Inmobiliario, Impuesto a la Construcción y tasas de salubridad/habilitación. |
| Ley N° 1294/1998 y Ley N° 1328/1998 | Ley de Marcas y Ley de Derechos de Autor y Derechos Conexos (DINAPI) | Regula el registro y valoración contable de activos intangibles (marcas, patentes, licencias de software) y regalías. |
| Ley N° 7021/2022 | De Suministro y Contrataciones Públicas (DNCP) | Regula los procesos de licitación, contratación administrativa, garantías y facturación de empresas proveedoras del Estado paraguayo. |

PARTE III. FUNCIONAMIENTO DE LOS SISTEMAS DE CONTADURÍA Y ADMINISTRACIÓN FINANCIERA DEL GOBIERNO

La contabilidad gubernamental y la administración financiera del sector público paraguayo se rigen por la Ley N° 1535/1999 'De Administración Financiera del Estado' (y sus actualizaciones mediante el Decreto N° 8127/2000, la Ley N° 7609/2025 y el Decreto N° 5311/2026), bajo la rectoría del Ministerio de Economía y Finanzas (MEF) a través de la Dirección General de Contabilidad Pública (DGCP), la Dirección General del Tesoro Público (DGTP) y la Dirección General de Presupuesto (DGP). Su principio rector es la centralización normativa y descentralización operativa.

> Principio de Integración Automática (Single Input / Base de Datos Única)  
> En el sector público paraguayo, la contabilidad no se lleva en paralelo al presupuesto ni a la tesorería. Cada transacción registrada en las Unidades de Administración y Finanzas (UAF/SUAF) de los Organismos y Entidades del Estado (OEE) genera simultáneamente, mediante matrices de conversión automática, el impacto presupuestario, patrimonial (asiento contable por partida doble en base devengado) y financiero (flujo de caja).

1. El Ecosistema Central: SIAF y SIARE (Ministerio de Economía y Finanzas)

El Sistema Integrado de Administración Financiera (SIAF) es el núcleo informático y normativo obligatorio para todos los Organismos y Entidades del Estado (Administración Central, Poderes Legislativo y Judicial, Entes Autónomos y Autárquicos, Universidades Nacionales, Gobernaciones y Empresas Públicas). Junto con los sistemas administrativos conexos conforma el Sistema Integrado de Administración de Recursos del Estado (SIARE).

| Sigla | Subsistema del SIAF | Funcionamiento Técnico y Contable |
|---|---|---|
| SIPP | Sistema Integrado de Programación Presupuestaria | Gestiona todo el ciclo presupuestario del Presupuesto General de la Nación (PGN): formulación, aprobación legislativa, programación financiera (Plan Financiero), modificaciones presupuestarias (reprogramaciones, ampliaciones) y control de créditos presupuestarios disponibles por Objeto del Gasto (OG) y Fuente de Financiamiento (FF 10 Recursos del Tesoro, FF 20 Recursos del Crédito Público, FF 30 Recursos Institucionales). |
| SICO | Sistema Integrado de Contabilidad | Es el motor de la Contabilidad Gubernamental administrado por la DGCP. Opera bajo el principio de lo devengado y partida doble, aplicando un Plan de Cuentas armonizado con las Normas Internacionales de Contabilidad del Sector Público (NICSP). Genera automáticamente los asientos contables a partir de las operaciones presupuestarias y financieras (bibliotecas de asientos prediseñados), produciendo balances institucionales y el Balance General Consolidado del Estado. |
| SITE | Sistema Integrado de Tesorería | Administrado por la DGTP. Gestiona la Cuenta Única del Tesoro (CUT), la programación mensual de caja (Plan de Caja), la recepción de Solicitudes de Transferencia de Recursos (STR) emitidas por las entidades, la emisión de Órdenes de Transferencia (OT) hacia el Banco Central del Paraguay (BCP) / BNF para el pago directo a proveedores y funcionarios, y la conciliación bancaria automática. |
| SIGADE | Sistema de Gestión y Análisis de la Deuda | Administra el endeudamiento público interno y externo, emisión de Bonos del Tesoro, préstamos con organismos multilaterales, cronogramas de amortización, intereses y comisiones, conectando los vencimientos directamente con el SIPP y el SICO. |

2. Sistemas Conexos del SIARE y Entidades de Control/Contratación

| Sistema | Entidad Rectora | Función e Interconexión con la Contabilidad Pública |
|---|---|---|
| SINARH | Sistema Nacional de Recursos Humanos | Administra el Anexo de Personal del PGN, legajos de funcionarios públicos, cargos, categorías salariales, liquidación de sueldos, descuentos jubilatorios (Caja Fiscal / IPS) y generación automática de planillas de pago conectadas al SIAF. |
| SIABYS / SICO-Bienes | Sistema Integrado de Administración de Bienes y Servicios | Registra el inventario físico y patrimonial de bienes de uso del Estado (inmuebles, rodados, maquinarias, equipos), altas por compra o donación, bajas, transferencias entre entidades y cálculo de depreciación/revalúo conectado al SICO. |
| SICP (DNCP) | Sistema de Información de las Contrataciones Públicas | Administrado por la Dirección Nacional de Contrataciones Públicas (Ley N° 7021/2022). Gestiona los llamados a licitación, Programa Anual de Contrataciones (PAC), emisión del Código de Contratación (CC) —requisito bloqueante en el SIAF para comprometer gastos— y el Registro de Proveedores del Estado (SIPE). |
| SNIP | Sistema Nacional de Inversión Pública | Evalúa y aprueba la viabilidad técnica y socioeconómica de los proyectos de inversión pública (código SNIP), condicionando su inclusión en el SIPP y ejecución en el SIAF. |
| SIT / SIS | Sistemas Tributario y Aduanero (Marangatú y SOFIA) | Administrados por la DNIT. Recaudan los ingresos fiscales y aduaneros; los ingresos percibidos en cuentas recaudadoras se consolidan diariamente en la Cuenta Única del Tesoro (SITE) y se contabilizan en el SICO. |
| Rendición de Cuentas (CGR) | Contraloría General de la República | Las instituciones públicas y municipalidades (estas últimas operan con sistemas contables municipales armonizados bajo supervisión de la DGCP y CGR) remiten electrónicamente sus informes financieros, ejecuciones presupuestarias y rendiciones de transferencias (FONACIDE/Royalties) para auditoría gubernamental. |

3. Flujo Operativo Paso a Paso: La Cadena de Ejecución del Gasto en el SIAF

Para comprender cómo operan en conjunto los subsistemas gubernamentales, toda erogación de una entidad pública (compra de bienes, contratación de servicios u obras) sigue obligatoriamente una cadena secuencial estricta donde cada etapa bloquea a la siguiente si no existe respaldo presupuestario o financiero:

| Etapa | Subsistemas Intervinientes | Operación Contable, Presupuestaria y Financiera |
|---|---|---|
| Paso 1 | Previsión Presupuestaria (SIPP / DNCP) | Antes de iniciar un llamado en la DNCP, la UAF verifica crédito disponible en el Plan Financiero (SIPP) y bloquea preventivamente los fondos mediante una Solicitud de Previsión Presupuestaria. |
| Paso 2 | Compromiso Presupuestario (SIPP + CC DNCP) | Adjudicada la compra y firmado el contrato, la DNCP emite el Código de Contratación (CC). La entidad registra el Compromiso en el SIAF vinculando el CC, el RUC del proveedor y el monto adjudicado, afectando definitivamente el crédito presupuestario. |
| Paso 3 | Obligación y Devengado Contable (SIPP + SICO) | Recibido el bien o servicio a conformidad y emitida la factura electrónica (SIFEN) por el proveedor, la UAF carga la Obligación. En este instante el SICO genera automáticamente el asiento contable de partida doble (Gasto/Activo vs. Cuentas a Pagar) bajo el principio de lo devengado y practica las retenciones impositivas legales (IVA, IRE). |
| Paso 4 | Solicitud de Transferencia de Recursos (SITE) | Con la obligación aprobada y dentro del cupo mensual del Plan de Caja, la entidad genera una STR solicitando al Tesoro Público (DGTP) la transferencia de fondos. |
| Paso 5 | Pago y Cancelación Contable (SITE + SICO + BCP) | La DGTP aprueba la STR y emite una Orden de Transferencia (OT) electrónica al Banco Central del Paraguay (BCP), acreditando el importe neto directamente en la cuenta bancaria del proveedor. Simultáneamente, el SICO registra el asiento de egreso/cancelación del pasivo y el SITE actualiza la conciliación bancaria. |

PARTE IV. ÁREAS TÉCNICAS Y OPERATIVAS DE CONTABILIDAD Y ADMINISTRACIÓN EMPRESARIAL

Para complementar el marco normativo y los sistemas públicos, esta sección sistematiza los criterios técnicos, contables, financieros, de auditoría y de gestión administrativa aplicables a las empresas privadas y entidades del tercer sector en Paraguay.

1. Contabilidad de Costos, Inventarios y Producción

| Área Técnica | Criterios Contables y Reglas Fiscales en Paraguay |
|---|---|
| Valuación de Inventarios (NIC 2 / IRE) | Métodos admitidos: Costo Promedio Ponderado (CPP), PEPS/FIFO e Identificación Específica. El método UEPS/LIFO está prohibido tanto por NIIF como por la DNIT (Decreto N° 3182/2019). |
| Sistemas de Costeo | • Costeo por Absorción (obligatorio para estados financieros externos y fines fiscales): incluye materiales directos, mano de obra directa y costos indirectos de fabricación (CIF fijos y variables).<br>• Costeo Variable / Directo (uso gerencial): separa costos fijos y variables para análisis de margen de contribución y punto de equilibrio.<br>• Acumulación por Órdenes de Trabajo (talleres, imprentas, constructoras) vs. por Procesos (industrias continuas, alimentos, bebidas). |
| Mermas, Desmedros y Bajas de Stock | Para que la destrucción o baja de mercaderías vencidas, averiadas o por merma extraordinaria sea deducible en el IRE, debe documentarse mediante acta notarial o certificación técnica y comunicarse previamente a la DNIT conforme a la reglamentación vigente, procediendo a su reversión de crédito fiscal IVA si correspondiere. |

2. Contabilidades Especializadas por Sector Económico

| Sector Especializado | Particularidades Contables, Operativas y Regulatorias |
|---|---|
| Agropecuaria y Ganadera (NIC 41) | • Valuación de activos biológicos (hacienda vacuna, cultivos) a valor razonable menos costos de venta o costo acumulado según etapa.<br>• Control de categorías de hacienda (terneros, desmamantes, vaquillas, novillos, vacas, toros), registros de procreo (pariciones), mortandad, consumo interno y respaldo obligatorio con Guías de Traslado y Cotas expedidas por SENACSA.<br>• Tratamiento de pasturas implantadas, mejoras rurales y depreciación de reproductores. |
| Constructora e Inmobiliaria (NIIF 15) | • Reconocimiento de ingresos a lo largo del tiempo según el método del grado de avance (porcentaje de obra certificada o costos incurridos vs. presupuesto total).<br>• Diferenciación contable y fiscal entre obras por administración, contratos llave en mano y loteamientos inmobiliarios (costo de urbanización distribuido por lote vendible). |
| Entidades Sin Fines de Lucro (ESFL / ONG) | • Contabilidad por fondos o proyectos (fondos restringidos vs. no restringidos), rendición de subvenciones y registro de donaciones en efectivo o especie.<br>• Exoneración del IRE e IVA en actividades propias sin fines de lucro (Art. 25 y Art. 100 Ley N° 6380/2019), manteniendo obligaciones formales (registro de comprobantes RG 90/2021, retenciones y cumplimiento ALA/CFT bajo Resolución SEPRELAD N° 490/2022). |
| Entidades Financieras, Seguros y Cooperativas | • Bancos y Financieras: Plan de cuentas único y régimen de previsiones por morosidad regulados por la Superintendencia de Bancos (BCP).<br>• Aseguradoras: Cálculo y contabilización de reservas matemáticas, de riesgos en curso y siniestros pendientes bajo normas de la Superintendencia de Seguros (SIS - BCP).<br>• Cooperativas: Plan de cuentas INCOOP, cálculo de excedentes repartibles, fondos irrepartibles (reserva legal, educación, solidaridad) y Balance Social Cooperativo. |

3. Regímenes Tributarios Especiales y Operaciones Internacionales

| Régimen / Norma | Funcionamiento Fiscal y Requerimientos Contables |
|---|---|
| Precios de Transferencia (Ley 6380/2019, Cap. III) | Aplica a contribuyentes del IRE que realicen operaciones con partes vinculadas residentes en el extranjero o con entidades ubicadas en países o jurisdicciones de baja o nula tributación (BONT), así como exportaciones de commodities (soja, maíz, trigo, aceites, etc.) bajo el método del Sexto Método / Precio Internacional. Exige la presentación del Estudio Técnico de Precios de Transferencia (ETPT) refrendado por profesional habilitado. |
| Régimen de Maquila (Ley N° 1064/1997) | Empresas maquiladoras que producen bienes o servicios para exportación por cuenta de una matriz extranjera. Tributan un Impuesto Único del 1% sobre el valor agregado en territorio nacional (o valor de factura de exportación, el mayor), con suspensión de aranceles e IVA en importación de materias primas y bienes de capital (cuenta corriente aduanera) y exoneración de IDU. |
| Zonas Francas (Ley N° 523/1995) e Inversiones (Ley N° 60/90) | • Zonas Francas: Usuarios comerciales e industriales tributan el Impuesto de Zona Franca del 0,5% sobre ingresos brutos por exportaciones a terceros países.<br>• Ley 60/90: Otorga exoneración de gravámenes aduaneros e IVA en la importación de bienes de capital para proyectos de inversión aprobados por el Consejo de Inversiones (MIC/MEF), además de exoneración de IDU sobre remesas de utilidades bajo ciertos montos de inversión. |
| Regímenes Aduaneros Especiales | Admisión temporaria para perfeccionamiento activo, depósito aduanero, exportación definitiva, despacho simplificado y Régimen de Turismo (Decreto N° 1931/2019, con base imponible reducida de IVA para bienes importados destinados a turistas no residentes). |

4. Administración Financiera, Indicadores y Evaluación de Proyectos

| Disciplina Financiera | Herramientas, Fórmulas y Aplicación Gerencial |
|---|---|
| Análisis de Estados Financieros (Ratios Clave) | • Liquidez: Liquidez Corriente (Activo Cte. / Pasivo Cte.), Prueba Ácida ((Activo Cte. - Inventarios) / Pasivo Cte.) y Capital de Trabajo Neto.<br>• Endeudamiento y Solvencia: Endeudamiento Total (Pasivo Total / Activo Total), Apalancamiento Financiero (Pasivo / Patrimonio Neto) y Cobertura de Intereses (EBIT / Gastos Financieros).<br>• Rentabilidad: Margen Bruto, Margen Operativo (EBITDA / Ventas), ROA (Utilidad Neta / Activo Total) y ROE (Utilidad Neta / Patrimonio Neto).<br>• Actividad / Rotación: Días de Inventario, Plazo Promedio de Cobro (Cuentas a Cobrar) y Plazo Promedio de Pago (Proveedores) para determinar el Ciclo de Conversión de Efectivo. |
| Matemática Financiera y Amortización de Deudas | • Cálculo de tasas nominales (TNA), efectivas (TEA) y equivalentes bajo interés simple y compuesto.<br>• Sistemas de amortización bancaria habituales en Paraguay: Sistema Francés (cuota constante, interés decreciente), Sistema Alemán (amortización de capital constante, cuota decreciente) y Sistema Americano (pago periódico de intereses y capital al vencimiento). |
| Evaluación de Proyectos y Presupuesto | • Criterios de decisión de inversión: Valor Actual Neto (VAN > 0), Tasa Interna de Retorno (TIR > WACC o tasa de corte), Periodo de Recuperación (Payback descontado) y Relación Beneficio/Costo.<br>• Presupuesto Maestro (ventas, producción, compras, gastos operativos, presupuesto de capital y Flujo de Caja proyectado) y análisis de Punto de Equilibrio (Costos Fijos / Margen de Contribución Unitario). |

5. Control Interno, Auditoría y Gestión de Riesgos Corporativos

| Área de Control | Estándares y Procedimientos Aplicables |
|---|---|
| Marco COSO I (Control Interno) y COSO ERM | Estructura de control basada en 5 componentes: (1) Ambiente de Control, (2) Evaluación de Riesgos, (3) Actividades de Control, (4) Información y Comunicación, y (5) Actividades de Monitoreo.<br>Controles operativos esenciales: segregación de funciones (autorización, custodia y registro), arqueos sorpresivos de caja y fondos fijos, conciliaciones bancarias mensuales, inventarios físicos rotativos y circularización de saldos a clientes y proveedores. |
| Auditoría Externa Impositiva (AEI - RG 30/2019) | Obligatoria para contribuyentes cuya facturación anual supere el umbral fijado por la DNIT. Comprende planificación basada en riesgos, evaluación del control interno, ejecución de pruebas de cumplimiento y pruebas sustantivas, revisión del cumplimiento tributario (IRE, IVA, retenciones, RG 90/2021) y emisión del Informe sobre Recomendaciones de Aspectos Tributarios y Dictamen de Auditoría. |
| Gobierno Corporativo y Cumplimiento (Compliance) | Implementación de directorios, sindicatura (obligatoria en Sociedades Anónimas según el Código Civil paraguayo), reglamentos internos, matrices de riesgos legales/fiscales y canales de denuncia ética. |

6. Administración General, Procesos y Gestión del Talento Humano

| Área Administrativa | Modelos de Gestión y Reglas Operativas en Paraguay |
|---|---|
| Planeación Estratégica y Organización | • Proceso Administrativo: Planeación, Organización, Dirección y Control.<br>• Herramientas de diagnóstico estratégico: Análisis FODA (Fortalezas, Oportunidades, Debilidades, Amenazas), análisis del macroentorno PESTEL, 5 Fuerzas de Porter y Cuadro de Mando Integral (Balanced Scorecard: perspectivas Financiera, Clientes, Procesos Internos y Aprendizaje/Crecimiento).<br>• Documentación organizacional: Organigramas, Manual de Organización y Funciones (MOF), Manual de Procedimientos y flujogramas de circuitos administrativos (ciclo de compras-pagos, ventas-cobranzas, tesorería y almacenes). |
| Gestión del Talento Humano y Liquidación Final | • Ciclo de vida del colaborador: Reclutamiento, selección, contratación (contrato a plazo fijo, indefinido o por obra), inducción, evaluación de desempeño (KPIs / OKRs) y capacitación.<br>• Cálculos críticos de desvinculación laboral (Código del Trabajo del Paraguay):<br>  - Preaviso (Art. 87): 30 días (hasta 1 año de antigüedad), 45 días (>1 a 5 años), 60 días (>5 a 10 años), 90 días (>10 años).<br>  - Indemnización por despido injustificado (Art. 91): 15 salarios diarios por cada año de servicio o fracción superior a 6 meses.<br>  - Estabilidad laboral (Art. 94): A los 10 años ininterrumpidos con el mismo empleador, el trabajador adquiere estabilidad; el despido injustificado obliga a reincorporación o doble indemnización.<br>  - Vacaciones causadas y proporcionales + Aguinaldo proporcional (1/12 de todo lo percibido en el año calendario, inembargable y exento de IPS/IRP). |
