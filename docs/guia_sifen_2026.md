<!-- Copia de la Guía Técnica SIFEN provista por el estudio (dic. 2026). Lo aplicado en el código está en docs/requisitos.md (sección 8). -->

GUÍA TÉCNICA, TRIBUTARIA Y OPERATIVA — REPÚBLICA DEL PARAGUAY
SIFEN (Sistema Integrado de Facturación Electrónica Nacional): Estructura XML, KuDE, CDC, Eventos, Contabilización e Integración con Aranduka y Marangatú
Actualizado a Diciembre 2026 | Conforme a Decreto N° 7795/2017, RG SET N° 23/2019, Manual Técnico v150 (DNIT), RG N° 90/2021 y Software Aranduka
Resumen Ejecutivo del Documento / • Sección 1: Marco normativo, modalidades de emisión (SIFEN vs. E-kuatia'i) y arquitectura completa del flujo electrónico ante la DNIT. / • Sección 2: Anatomía del CDC (44 dígitos), estructura técnica del archivo XML (nodos principales) y requisitos obligatorios del KuDE. / • Sección 3: Tipos de Documentos Tributarios Electrónicos (DTE), catálogo de Eventos SIFEN (cancelación, inutilización, conformidad, disconformidad, desconocimiento) y plazos legales. / • Sección 4: Integración operativa con Software Aranduka (IRP / RG 90/2021), contabilización en el Libro Diario y matriz de control de errores frecuentes.

1. MARCO NORMATIVO, MODALIDADES Y FLUJO OPERATIVO DEL SIFEN
El Sistema Integrado de Facturación Electrónica Nacional (SIFEN), administrado por la Dirección Nacional de Ingresos Tributarios (DNIT), regula la emisión, firma digital, transmisión, validación, conservación y consulta de Documentos Tributarios Electrónicos (DTE) en la República del Paraguay.
Aspecto | Detalle Técnico y Normativo | Impacto Operativo y Fiscal
Base Legal Principal | Decreto N° 7795/2017, RG SET N° 23/2019, Manual Técnico SIFEN v150 y resoluciones de obligatoriedad por grupos de contribuyentes DNIT. | Los DTE aprobados por SIFEN tienen idéntica validez jurídica, contable y tributaria que los documentos preimpresos y autoimpresos.
Modalidad 1: SIFEN (Facturador Electrónico) | Para empresas con sistema propio (ERP/software contable) o proveedor tecnológico autorizado. Requiere Certificado Digital Cualificado (F1/F2) y homologación vía Web Services (SOAP/XML). | Permite emisión masiva o síncrona/asíncrona de todos los DTE (Factura, Autofactura, Nota de Crédito/Débito y Nota de Remisión).
Modalidad 2: E-kuatia'i (Facturador Gratuito) | Solución gratuita provista por la DNIT en la nube para pequeños contribuyentes (IRP, IRE Simple/Resimple, IVA). Utiliza Certificado Digital en la nube gestionado por la DNIT. | Ideal para profesionales independientes (IRP) y microempresas; emite Facturas Electrónicas, Notas de Crédito y Notas de Débito sin costo de software.
Documento Legal vs. Representación Gráfica | El archivo XML firmado digitalmente y aprobado por la DNIT (con CDC) es el único documento legal y tributario original. El KuDE (PDF o ticket) es solo su representación gráfica. | Tanto el emisor como el receptor deben resguardar el archivo XML aprobado durante 5 años (prescripción tributaria Art. 164 Ley 125/91).

Ciclo de Vida y Flujo de Validación en Tiempo Real
Etapa del Flujo | Descripción Técnica del Proceso
Paso 1: Generación del XML | El sistema ERP/contable construye el archivo XML siguiendo el esquema XSD del Manual Técnico v150 (datos del emisor, receptor, ítems, tasas IVA 10%/5%/exento y totales).
Paso 2: Cálculo del CDC y Firma | Se genera el Código de Control (CDC) de 44 dígitos y se firma el nodo <DE> utilizando el Certificado Digital Cualificado (estándar XML-DSig SHA-256).
Paso 3: Transmisión Web Service | El XML firmado se envía al Web Service de Recepción de la DNIT (síncrono para 1 DTE o por lotes de hasta 50 DTE).
Paso 4: Validación DNIT | La DNIT verifica en segundos: RUC activo, timbrado electrónico vigente, firma digital válida, consistencia aritmética de impuestos y secuencia numérica.
Paso 5: Respuesta y Entrega | Si es válido, devuelve estado 'Aprobado' (código 0260). El emisor entrega al cliente el XML aprobado + KuDE (PDF/ticket con código QR).

2. ANATOMÍA DEL CDC, ESTRUCTURA DEL XML Y REQUISITOS DEL KUDE
2.1. Estructura del Código de Control (CDC — 44 Dígitos)
Todo Documento Tributario Electrónico se identifica de forma única e irrepetible mediante el CDC (44 caracteres numéricos), cuya composición permite validar la autenticidad del comprobante sin conexión:
Posición y Longitud | Campo Técnico | Valores y Regla de Validación
Posiciones 01–02 (2 díg.) | Tipo de Documento Electrónico (iTiDE) | 01=Factura Elec., 04=Autofactura, 05=Nota Crédito, 06=Nota Débito, 07=Nota Remisión.
Posiciones 03–10 (8 díg.) | RUC del Emisor (sin dígito verificador) | Relleno con ceros a la izquierda (ej. 80012345).
Posición 11 (1 díg.) | Dígito Verificador (DV) del RUC Emisor | Dígito verificador oficial del RUC en la DNIT.
Posiciones 12–14 (3 díg.) | Código de Establecimiento | Número de sucursal o casa matriz autorizada en el timbrado (ej. 001).
Posiciones 15–17 (3 díg.) | Punto de Expedición | Caja o terminal de facturación autorizada (ej. 001).
Posiciones 18–24 (7 díg.) | Número del Documento | Numeración correlativa de 7 dígitos (ej. 0001450).
Posición 25 (1 díg.) | Tipo de Contribuyente Emisor | 1=Persona Física, 2=Persona Jurídica.
Posiciones 26–33 (8 díg.) | Fecha de Emisión (AAAAMMDD) | Formato año, mes y día sin guiones (ej. 20261201).
Posición 34 (1 díg.) | Tipo de Emisión (iTipEmi) | 1=Normal (en línea), 2=Contingencia (fuera de línea por falla técnica).
Posiciones 35–43 (9 díg.) | Código de Seguridad Aleatorio | Número aleatorio de 9 dígitos generado por el sistema emisor.
Posición 44 (1 díg.) | Dígito Verificador del CDC | Calculado mediante algoritmo Módulo 11 sobre los 43 dígitos anteriores.

2.2. Estructura Jerárquica del Archivo XML (Manual Técnico v150)
Para integrar la lectura o generación de facturas electrónicas en sistemas contables (como Aranduka o ERP propios), los nodos esenciales del XML del SIFEN son:
<rDE xmlns="http://ekuatia.set.gov.py/sifen/xsd"> /   <dVerFor>150</dVerFor> /   <DE Id="01800123456001001000145022026120119876543218"> <!-- CDC de 44 dígitos --> /     <gOpeDE> /       <iTipEmi>1</iTipEmi> <!-- 1: Normal | 2: Contingencia --> /       <dCodSeg>987654321</dCodSeg> /     </gOpeDE> /     <gTimb> /       <iTiDE>1</iTiDE> <!-- 1: Factura Electrónica --> /       <dNumTim>16543210</dNumTim> <!-- Número de Timbrado Electrónico --> /       <dEst>001</dEst> <dPunExp>001</dPunExp> <dNumDoc>0001450</dNumDoc> /       <dFeIniT>2026-01-01</dFeIniT> /     </gTimb> /     <gDatGralOpe> /       <dFeEmiDE>2026-12-01T14:30:00</dFeEmiDE> /       <gOpeCom><iTipTra>1</iTipTra><iTImp>1</iTImp><cMoneOpe>PYG</cMoneOpe></gOpeCom> /       <gEmis><dRucEm>80012345</dRucEm><dDVEmi>6</dDVEmi><dNomEmi>EMPRESA EJEMPLO S.A.</dNomEmi></gEmis> /       <gDatRec><iNatRec>1</iNatRec><dRucRec>4567890</dRucRec><dDVRec>1</dDVRec><dNomRec>CLIENTE S.R.L.</dNomRec></gDatRec> /     </gDatGralOpe> /     <gDtipDE> /       <gCamFE><iIndPres>1</iIndPres></gCamFE> /       <gCamCond><iCondOpe>1</iCondOpe></gCamCond> <!-- 1: Contado | 2: Crédito --> /       <gCamItem> /         <dCodInt>ART-01</dCodInt><dDesProSer>SERVICIO DE CONSULTORÍA</dDesProSer> /         <dCantProSer>1</dCantProSer><gValorItem><dPUniProSer>11000000</dPUniProSer></gValorItem> /         <gCamIVA><iAfecIVA>1</iAfecIVA><dPropIVA>100</dPropIVA><dTasaIVA>10</dTasaIVA> /                  <dBasGravIVA>10000000</dBasGravIVA><dLiqIVAItem>1000000</dLiqIVAItem></gCamIVA> /       </gCamItem> /     </gDtipDE> /     <gTotSub> /       <dSub10>11000000</dSub10><dTotOpe>11000000</dTotOpe><dTotGralOpe>11000000</dTotGralOpe> /       <dIVA10>1000000</dIVA10><dTotIVA>1000000</dTotIVA> /     </gTotSub> /   </DE> /   <Signature xmlns="http://www.w3.org/2000/09/xmldsig#">...</Signature> /   <gCamFuFD><dCarQR>https://ekuatia.set.gov.py/consultas/qr?...</dCarQR></gCamFuFD> / </rDE>

2.3. Requisitos Obligatorios del KuDE (Representación Gráfica)
El KuDE (formato A4 PDF o cinta de papel térmica mínimo 58 mm) debe contener obligatoriamente: (1) Leyenda 'KuDE de Factura Electrónica' (o del DTE que corresponda), (2) Datos completos del emisor y timbrado electrónico, (3) Datos del receptor (RUC/CI/Pasaporte/Innóminado), (4) Detalle de ítems, subtotales exentos, 5%, 10% y liquidación del IVA, (5) El CDC de 44 dígitos impreso en grupos de 4 dígitos, y (6) El Código QR dinámico que dirige a la URL oficial de consulta en e-Kuatia.
3. CATÁLOGO DE DOCUMENTOS (DTE) Y EVENTOS DEL SIFEN
3.1. Tipos de Documentos Tributarios Electrónicos (DTE)
Código y Tipo de DTE | Finalidad Operativa | Efecto Contable y Tributario (RG 90/2021)
01 — Factura Electrónica | Respalda ventas locales de bienes, prestación de servicios y exportaciones (contado o crédito). | RG 90/2021 Cód. 101. Genera IVA Débito Fiscal (emisor) e IVA Crédito Fiscal / Gasto deducible (receptor).
04 — Autofactura Electrónica | Respalda compras de bienes o servicios a personas físicas no obligadas a expedir comprobantes. | RG 90/2021 Cód. 109. Documenta costo/gasto deducible en IRE/IRP; requiere retención cuando corresponda.
05 — Nota de Crédito Electrónica | Documenta devoluciones de mercaderías, descuentos posteriores a la facturación o anulaciones parciales/totales. | RG 90/2021 Cód. 110. Debe referenciar obligatoriamente el CDC de la Factura Electrónica original.
06 — Nota de Débito Electrónica | Documenta recargos posteriores a la emisión de la factura (intereses por mora, ajustes de precio o fletes). | RG 90/2021 Cód. 111. Aumenta el valor de la operación original y su respectivo IVA Débito/Crédito.
07 — Nota de Remisión Electrónica | Respalda el traslado físico de mercaderías dentro del territorio nacional (ventas, traslados entre depósitos, consignación). | No tiene efecto impositivo directo, pero es obligatoria para el transporte de cargas (control DNIT en ruta).

3.2. Eventos del Emisor y del Receptor (Gestión Post-Aprobación)
En el SIFEN no existen 'facturas anuladas con sello'. Toda modificación o rechazo posterior a la aprobación de la DNIT se ejecuta mediante Eventos electrónicos firmados:
Evento SIFEN | Actor | Plazo Legal | Efecto Jurídico, Contable y Fiscal
Evento de Cancelación (Emisor) | Emisor | Hasta 48 horas corridas desde la aprobación del DTE por la DNIT (para Facturas) o antes del inicio del traslado (Nota de Remisión). | Anula completamente los efectos fiscales y contables del DTE sin necesidad de emitir Nota de Crédito. Pasadas las 48 hs, solo procede Nota de Crédito.
Evento de Inutilización (Emisor) | Emisor | Dentro de los primeros 15 días del mes siguiente al salto numérico. | Informa a la DNIT que un rango de números correlativos de DTE no fue utilizado ni será emitido (evita huecos numéricos en auditoría).
Evento de Conformidad (Receptor) | Receptor | Hasta 45 días corridos desde la recepción del DTE. | El comprador confirma expresamente que recibió los bienes/servicios y acepta el comprobante (impide que el emisor lo cancele unilateralmente).
Evento de Disconformidad (Receptor) | Receptor | Hasta 45 días corridos desde la recepción del DTE. | El comprador rechaza comercialmente el comprobante (por error de monto, cantidad o precio) para que el emisor emita una Nota de Crédito.
Evento de Desconocimiento (Receptor) | Receptor | Sin límite rígido (recomendado dentro del mes fiscal). | El contribuyente declara que nunca realizó la operación con ese emisor (protección contra facturación apócrifa o uso indebido de RUC).

4. INTEGRACIÓN CON SOFTWARE ARANDUKA, CONTABILIZACIÓN Y CONTROL
4.1. Integración Operativa con el Software Aranduka (IRP / RG 90/2021)
El Software Aranduka es la herramienta oficial de la DNIT utilizada por contribuyentes del Impuesto a la Renta Personal (IRP — Rentas de Servicios Personales y Ganancias de Capital) y estudios contables para registrar ingresos, egresos y generar los archivos de la RG N° 90/2021. La integración con los comprobantes electrónicos SIFEN opera en tres vías:
Mecanismo de Integración | Procedimiento Técnico | Beneficio Contable y Tributario
1. Descarga e Importación Masiva desde Marangatú | En el Sistema Marangatú (menú 'Consultas > Comprobantes Electrónicos / Virtuales'), el contribuyente o contador descarga el reporte consolidado en formato CSV/Excel o los XML emitidos y recibidos en el mes. | Permite importar masivamente todas las Facturas Electrónicas y Notas de Crédito al módulo de 'Ingresos' y 'Egresos' de Aranduka sin tipeo manual, eliminando errores de RUC, timbrado y montos.
2. Lectura Directa de Archivos XML SIFEN | Aranduka y los sistemas contables compatibles permiten seleccionar una carpeta con archivos XML recibidos por correo electrónico del proveedor. | El software extrae automáticamente los nodos <gEmis>, <gTimb>, <dFeEmiDE>, <gTotSub> y el <DE Id> (CDC de 44 dígitos), validando que el RUC del receptor coincida con el contribuyente.
3. Generación de Archivo TXT/ZIP (RG 90/2021) | Una vez clasificados los ingresos y egresos (deducibles en IRP / IVA), Aranduka genera el archivo comprimido ZIP para su presentación mensual (Obligación 955) o anual (Obligación 956). | Al tratarse de DTE del SIFEN, el campo 'Timbrado' y 'N° de Comprobante' ya están prevalidados por la DNIT, evitando rechazos de lote en Marangatú.

4.2. Modelo de Contabilización en el Libro Diario (Comprobantes SIFEN)
Asiento | Fecha | Código | Cuenta Contable | Debe (Gs.) | Haber (Gs.) | Glosa y Referencia SIFEN / CDC
010 | 01/12/2026 | 1.01.02.001 | Clientes Locales (Deudores por Ventas) | 11.000.000 | 0 | Factura Electrónica N° 001-001-0001450 (CDC ...543218) — Aprobada SIFEN.
010 | 01/12/2026 | 4.01.01 | Ventas de Mercaderías Gravadas 10% | 0 | 10.000.000 | Ingreso gravado devengado (imputa IVA e IRE en RG 90/2021).
010 | 01/12/2026 | 2.01.03.001 | IVA Débito Fiscal 10% | 0 | 1.000.000 | Débito fiscal liquidado en XML nodo <dTotIVA>.
011 | 02/12/2026 | 5.02.04 | Honorarios y Servicios Profesionales | 2.000.000 | 0 | Factura Electrónica E-kuatia'i N° 001-001-0000089 recibida de consultor.
011 | 02/12/2026 | 1.01.03.001 | IVA Crédito Fiscal 10% | 200.000 | 0 | Crédito fiscal deducible validado con XML y QR en e-Kuatia.
011 | 02/12/2026 | 1.01.01.003 | Bancos Cuenta Corriente | 0 | 2.200.000 | Pago vía transferencia SIPAP.
012 | 03/12/2026 | 4.01.09 | (-) Devoluciones y Descuentos s/ Ventas | 1.000.000 | 0 | Nota de Crédito Electrónica N° 001-001-0000012 asociada a CDC ...543218.
012 | 03/12/2026 | 2.01.03.001 | IVA Débito Fiscal 10% | 100.000 | 0 | Ajuste de IVA Débito por devolución documentada en DTE 05.
012 | 03/12/2026 | 1.01.02.001 | Clientes Locales (Deudores por Ventas) | 0 | 1.100.000 | Disminución de saldo a cobrar al cliente.
TOTAL | 03/12/2026 | CONTROL | SUMAS IGUALES DE REGISTRACIÓN SIFEN | 14.300.000 | Partida doble verificada y conciliada contra XML aprobados.

4.3. Matriz de Errores Frecuentes y Auditoría de Comprobantes Electrónicos
Riesgo / Error Frecuente | Causa Técnica o Legal | Control Preventivo Recomendado
Contabilizar un KuDE sin verificar estado 'Aprobado' en DNIT | Un PDF (KuDE) puede imprimirse antes de la aprobación o corresponder a un DTE rechazado/cancelado. | Escanear el QR o consultar el CDC de 44 dígitos en e-Kuatia antes de deducir el IVA Crédito Fiscal o gasto en IRE/IRP.
Conservar únicamente el PDF (KuDE) y borrar el archivo XML | El KuDE carece de validez legal sin el archivo XML firmado digitalmente. | Configurar respaldo automático en la nube de todos los XML emitidos y recibidos por un mínimo de 5 años.
Intentar emitir Nota de Crédito dentro de las 48 hs para anular | Si hubo error de emisión y aún no pasaron 48 hs ni hubo Conformidad del receptor, corresponde Evento de Cancelación. | Ejecutar Evento de Cancelación dentro de las 48 hs para anular el DTE de raíz; usar Nota de Crédito solo tras vencido ese plazo o por devoluciones parciales.
Duplicar registro en RG 90/2021 (Marangatú) | Los DTE del SIFEN ya figuran en la base de la DNIT; cargarlos dos veces duplica ingresos o compras. | Conciliar mensualmente el reporte de Comprobantes Electrónicos de Marangatú contra el Libro Mayor antes de confirmar la Obligación 955.
