"""Parámetros de configuración del sistema (moneda, país, valores legales)."""
from __future__ import annotations

import os
import sqlite3

# Configuración por defecto: Paraguay, guaraníes.
# (más adelante se podrá elegir otro país / moneda al inicializar la base)
DEFAULTS: dict[str, str] = {
    "pais": "PY",
    "moneda": "PYG",
    "moneda_simbolo": "Gs",
    "moneda_decimales": "0",
    "moneda_sep_miles": ".",
    # --- valores legales Paraguay (parametrizables; actualícense por decreto/ley) ---
    "py_salario_minimo": "2798309",     # jornal mínimo legal mensual vigente
    "py_ips_obrero": "0.09",            # aporte del trabajador (9%)
    "py_ips_patronal": "0.165",         # aporte del empleador (16,5%)
    "py_jornada_mensual_horas": "208",  # 8 h x 26 días
    "py_iva_general": "0.10",            # IVA 10%
    "py_iva_reducido": "0.05",           # IVA 5%
    # --- servicios digitales del exterior (autofactura, opt-in — ver contabilidad/facturas.py) ---
    "py_servext_iva_tasa": "1.00",        # % del IVA que se autoliquida (100% = autofactura completa)
    "py_servext_inr_tasa": "0.045",       # INR efectivo servicios digitales del exterior (RG 76/2020)
    "servext_cuenta_ret_iva": "4754",     # cuenta pasivo separada de 4752 (retenciones a proveedores locales)
    # --- retenciones a terceros (Paraguay) ---
    "es_agente_retencion": "0",          # 1 = la empresa fue designada agente de retención por la SET
    "py_ret_iva_tasa": "0.30",           # % del IVA a retener al proveedor (agente de retención)
    "py_ret_renta_tasa": "0.0",          # % de la base a retener por renta (según caso; 0 = no aplica)
    "ret_establecimiento": "001",        # comprobante de retención: establecimiento
    "ret_punto": "001",                  # comprobante de retención: punto de expedición
    "ret_timbrado": "",                  # timbrado del comprobante de retención (si es distinto del de facturas)
    # --- IRP (renta personal, Ley 6380) — para clientes persona física ---
    "py_irp_umbral": "80000000",         # ingreso bruto anual desde el que se es contribuyente
    "py_irp_capital_tasa": "0.08",       # tasa de las rentas y ganancias de capital
    # --- IRE (renta empresarial, Ley 6380) — para clientes persona jurídica ---
    "py_ire_tasa": "0.10",               # tasa del IRE general
    "py_ire_simple_umbral": "2000000000",  # ingreso anual máx. para IRE SIMPLE
    # --- anticipos del impuesto a la renta (a cuenta del ejercicio) ---
    "py_anticipo_cuotas": "4",           # cantidad de anticipos
    "py_anticipo_pct": "0.25",           # % de cada cuota sobre el impuesto del año anterior
    "py_anticipo_meses": "5,7,9,11",     # meses del año en que vence cada cuota
    "py_anticipo_cuenta": "4774",        # cuenta del activo donde se registran los anticipos pagados
    "py_anticipo_ire_exento_hasta": "10000000",  # IRE: sin anticipos si el promedio de 3 años ≤ esto (RG 123/2022)
    "py_venc_dias_aviso": "7",           # días de anticipación de la franja ámbar del calendario del estudio
    # --- facturación electrónica (SIFEN) — completar con los datos reales del emisor ---
    "fe_ruc": "80000000",               # RUC del emisor sin DV
    "fe_dv": "0",
    "fe_razon_social": "Aranduka",
    "fe_timbrado": "12345678",
    "fe_establecimiento": "001",
    "fe_punto": "001",
    "fe_tipo_contribuyente": "2",        # 1 persona física, 2 persona jurídica
    "fe_tipo_emision": "1",              # 1 normal, 2 contingencia
    "fe_ambiente": "test",               # test | produccion
    "fe_csc": "",                        # Código de Seguridad del Contribuyente (lo entrega la SET)
    "fe_id_csc": "0001",                 # identificador del CSC
    "fe_timbrado_vence": "",             # fecha de vencimiento del timbrado (AAAA-MM-DD)
    # datos que exige el esquema de SIFEN para firmar y enviar el DE a la SET
    "fe_timbrado_inicio": "",            # inicio de vigencia del timbrado (AAAA-MM-DD)
    "fe_nombre_fantasia": "",
    "fe_direccion": "",
    "fe_num_casa": "",
    "fe_departamento": "",               # código SIFEN (1 Capital … 18 Canindeyú)
    "fe_distrito": "",                   # código SIFEN del distrito
    "fe_distrito_desc": "",
    "fe_ciudad": "",                     # código SIFEN de la ciudad
    "fe_ciudad_desc": "",
    "fe_telefono": "",
    "fe_email": "",
    "fe_denominacion_suc": "",
    "fe_actividad_codigo": "",           # actividad económica principal (como en el RUC)
    "fe_actividad_desc": "",
    "representante_legal": "",           # libro laboral del MTESS (Res. 462/2026)
    "mtess_numero_patronal": "",         # N° patronal del REOP
    "fe_tipo_regimen": "",
    "fe_tipo_transaccion": "1",          # 1 mercadería, 2 servicios, 3 mixto
    "fe_presencia": "1",                 # 1 presencial, 2 electrónica…
    # --- seguridad ---
    "seguridad_activa": "0",             # 1 = la API exige sesión y permisos por rol
    # --- lectura de facturas por foto (OCR + modelo de visión) ---
    "ocr_ia_activo": "1",               # 1 = usar el modelo de visión si hay API key (lee manuscritas)
    "ocr_ia_modelo": "claude-sonnet-5",
    # cómo trabajan juntas las IA gratis: dudosa = otras opinan solo si la lectura
    # sale dudosa (suma los cupos: más fotos por día); siempre = todas leen cada
    # foto; nunca = la primera que responda. Ver contabilidad/ocr.py, _CONSENSO.
    "ocr_consenso": "dudosa",
    # la API key se toma de la variable de entorno ARANDUKA_OCR_API_KEY / ANTHROPIC_API_KEY
    # --- consulta de padrón RUC (DNIT) ---
    "ruc_lookup_online": "1",            # 1 = consultar un servicio online si el RUC no está en la caché
    "ruc_lookup_url": "https://ruc.sun.com.py/api/ruc/",
    "ruc_lookup_api_key": "",
    # --- recordatorios por email (SMTP) — solo base de control ---
    "smtp_host": "",
    "smtp_port": "",
    "smtp_user": "",
    "smtp_pass": "",
    "smtp_from": "",
    "smtp_tls": "starttls",              # starttls | ssl | no
    "avisos_email_a": "",                # destinatario(s), separados por coma
    "avisos_email_activo": "0",
}


def poblar_defaults(con: sqlite3.Connection, sobrescribir: bool = False) -> None:
    for clave, valor in DEFAULTS.items():
        if sobrescribir:
            con.execute("INSERT INTO parametro (clave, valor) VALUES (?, ?) "
                        "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor", (clave, valor))
        else:
            con.execute("INSERT OR IGNORE INTO parametro (clave, valor) VALUES (?, ?)", (clave, valor))
    con.commit()


def get(con: sqlite3.Connection, clave: str, defecto: str | None = None) -> str:
    fila = con.execute("SELECT valor FROM parametro WHERE clave = ?", (clave,)).fetchone()
    if fila is not None:
        return fila[0]
    return DEFAULTS.get(clave, defecto)


def get_muchos(con: sqlite3.Connection, claves) -> dict[str, str]:
    """Lee varios parámetros en UNA sola consulta (evita N round trips)."""
    claves = list(claves)
    if not claves:
        return {}
    marc = ",".join("?" for _ in claves)
    filas = con.execute(
        f"SELECT clave, valor FROM parametro WHERE clave IN ({marc})", claves).fetchall()
    hallados = {f[0]: f[1] for f in filas}
    return {k: hallados.get(k, DEFAULTS.get(k)) for k in claves}


def get_float(con: sqlite3.Connection, clave: str, defecto: float = 0.0) -> float:
    v = get(con, clave)
    return float(v) if v is not None else defecto


def get_int(con: sqlite3.Connection, clave: str, defecto: int = 0) -> int:
    v = get(con, clave)
    return int(float(v)) if v is not None else defecto


def set(con: sqlite3.Connection, clave: str, valor, nota: str | None = None) -> None:
    con.execute(
        "INSERT INTO parametro (clave, valor, nota) VALUES (?, ?, ?) "
        "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor, "
        "nota = COALESCE(excluded.nota, parametro.nota)",
        (clave, str(valor), nota),
    )
    con.commit()


def decimales(con: sqlite3.Connection) -> int:
    return get_int(con, "moneda_decimales", 2)


def seguridad_activa(con: sqlite3.Connection) -> bool:
    """La seguridad está activa si el parámetro es "1" o si la variable de entorno
    ARANDUKA_SEGURIDAD_ACTIVA es "1" (útil para forzarla en un despliegue)."""
    if os.environ.get("ARANDUKA_SEGURIDAD_ACTIVA", "").strip() == "1":
        return True
    return get(con, "seguridad_activa", "0") == "1"


def redondear(con: sqlite3.Connection, x: float) -> float:
    return round(x, decimales(con))


def formato(con: sqlite3.Connection, x: float) -> str:
    d = decimales(con)
    simbolo = get(con, "moneda_simbolo", "")
    txt = f"{x:,.{d}f}"
    if get(con, "moneda_sep_miles", ",") == ".":
        txt = txt.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{simbolo} {txt}".strip()
