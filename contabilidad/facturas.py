"""Carga de facturas de compra y de venta (Paraguay).

Una factura genera:
  - su asiento contable (con el IVA desglosado 10% / 5% / exentas),
  - el documento en cuentas por cobrar / por pagar,
  - opcionalmente el cobro/pago inmediato (condición CONTADO),
  - opcionalmente el documento electrónico (SIFEN) para las ventas.

Los precios se ingresan **con IVA incluido** (criterio habitual en Paraguay).
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date

from . import asientos, cartera, centros, config, facturacion_electronica as fe, inventario as inv
from .asientos import Linea
from .db import auditar
from .inventario import ErrorInventario

IVA_10 = 0.10
IVA_5 = 0.05

CUENTA_CLIENTE = "4300"
CUENTA_PROVEEDOR = "4000"
CUENTA_IVA_CREDITO = "4700"
CUENTA_IVA_DEBITO = "4750"
CUENTA_VENTA_DEF = "7000"
CUENTA_COMPRA_DEF = "6000"

# cuentas que son "patas fijas" del asiento de factura: no pueden ser la contrapartida
CUENTAS_RESERVADAS = {CUENTA_CLIENTE, CUENTA_PROVEEDOR, CUENTA_IVA_CREDITO, CUENTA_IVA_DEBITO}

# Imputación automática por palabra clave (nombre del tercero + detalle + texto OCR).
# El orden importa: gana la primera regla que matchea. El usuario siempre puede
# corregir en el formulario, y esa corrección se recuerda en la ficha del tercero.
REGLAS_CUENTA = [
    ("COMPRA", r"alquiler|arrendamiento|locaci[oó]n|inmobiliaria", "6210"),
    ("COMPRA", r"mantenimiento|reparaci[oó]n|repuesto|taller|service|gomer[ií]a", "6220"),
    ("COMPRA", r"honorario|profesional|consultor[ií]a|estudio jur|abogad|contad|escriban|gestor[ií]a", "6230"),
    ("COMPRA", r"librer[ií]a|resma|papel|tinta|t[oó]ner|cartucho|[uú]tiles de oficina|birome|cuaderno", "6240"),
    ("COMPRA", r"combustible|nafta|gasoil|di[eé]sel|lubricante|petropar|shell|puma|copetrol|barcos", "6250"),
    ("COMPRA", r"flete|encomienda|transporte de carga|log[ií]stica|courier|mudanza", "6260"),
    ("COMPRA", r"publicidad|propaganda|marketing|aviso|cartel|imprenta.*volante|redes sociales", "6270"),
    ("COMPRA", r"\bande\b|essap|copaco|tigo|personal|claro|vox|internet|energ[ií]a el[eé]ctrica|agua corriente|telefon", "6280"),
    ("COMPRA", r"inter[eé]s|comisi[oó]n bancaria|gasto financiero|mora punitorio", "6620"),
    ("COMPRA", r"notebook|computador|laptop|impresora|monitor|servidor|escritorio|silla|mueble|estanter[ií]a|heladera|aire acondicionado", "2180"),
    ("COMPRA", r"veh[ií]culo|camioneta|autom[oó]vil|moto\b|rodado", "2190"),
    ("COMPRA", r"sueldo|salario|jornal|remuneraci[oó]n", "6400"),
    ("VENTA", r"inter[eé]s ganado|inter[eé]s cobrado|renta financiera", "7600"),
    ("VENTA", r"servicio|honorario|asesor[ií]a|consultor[ií]a|mano de obra|instalaci[oó]n|mantenimiento|flete", "7050"),
    ("VENTA", r"alquiler|arrendamiento", "7690"),
]

# rubro que devuelve la IA al leer la factura -> cuenta
RUBRO_CUENTA = {
    "mercaderia": "6000", "servicios_basicos": "6280", "alquiler": "6210",
    "honorarios": "6230", "utiles_libreria": "6240", "combustible": "6250",
    "flete": "6260", "publicidad": "6270", "mantenimiento": "6220",
    "seguros": "6290", "intereses": "6620", "bien_de_uso": "2180",
    "rodado": "2190", "sueldos": "6400", "impuestos": "6290",
    "venta_mercaderia": "7000", "venta_servicios": "7050", "otros": None,
}


class ErrorFactura(Exception):
    pass


@dataclass
class Item:
    descripcion: str
    precio_unitario: float          # con IVA incluido (salvo SERVICIO_EXTERIOR, ver registrar())
    cantidad: float = 1
    iva_tasa: float = IVA_10        # 0.10 / 0.05 / 0
    afectacion_iva: str | None = None   # solo se mira si iva_tasa==0: None/'EXENTA' | 'EXPORTACION'
    sku: str | None = None          # si coincide con un producto de inventario.py, mueve stock


def _dec(con):
    return config.get_int(con, "moneda_decimales", 2)


def _afectacion(it: Item) -> str:
    """'GRAVADA' si tiene tasa; si no, 'EXENTA' (default) o 'EXPORTACION' — tasa 0%
    que, a diferencia de la exenta genuina, preserva el derecho a crédito fiscal."""
    if abs(it.iva_tasa) > 1e-6:
        return "GRAVADA"
    af = (it.afectacion_iva or "EXENTA").upper()
    if af not in ("EXENTA", "EXPORTACION"):
        raise ErrorFactura(f"afectacion_iva inválida: {it.afectacion_iva!r}")
    return af


def calcular_totales(items: list[Item], dec: int = 0, *, iva_incluido: bool = True) -> dict:
    """`iva_incluido=False` es para servicios del exterior: el proveedor extranjero
    NO factura con IVA incluido (no es contribuyente paraguayo), así que
    `precio_unitario` ya es la base y el IVA autoliquidado se suma aparte, en vez
    de extraerse de adentro del bruto."""
    g10 = i10 = g5 = i5 = ex = exp_ = 0.0
    b10 = b5 = 0.0      # bruto (con IVA) por tasa
    for it in items:
        bruto = it.cantidad * it.precio_unitario
        if abs(it.iva_tasa - IVA_10) < 1e-6 or abs(it.iva_tasa - IVA_5) < 1e-6:
            tasa = IVA_10 if abs(it.iva_tasa - IVA_10) < 1e-6 else IVA_5
            if iva_incluido:
                base = bruto / (1 + tasa)
                iva_it = bruto - base
            else:
                # el proveedor exterior NO factura IVA: "total" (lo que se le debe)
                # es la base tal cual; el IVA autoliquidado es un pasivo aparte con
                # el fisco, no algo que se le sume a lo que se le paga al proveedor.
                base = bruto
                iva_it = bruto * tasa
            if tasa == IVA_10:
                g10 += base; i10 += iva_it; b10 += bruto
            else:
                g5 += base; i5 += iva_it; b5 += bruto
        else:
            if abs(it.iva_tasa) > 1e-6:
                # antes una tasa mal tipeada (7%, 10 en vez de 0.10) se tomaba
                # en silencio como exenta y el IVA desaparecía del asiento
                raise ErrorFactura(f"Tasa de IVA inválida: {it.iva_tasa!r} (usar 0.10, 0.05 o 0)")
            if _afectacion(it) == "EXPORTACION":
                exp_ += bruto
            else:
                ex += bruto
    r = lambda x: round(x, dec)
    g10, g5, ex, exp_ = r(g10), r(g5), r(ex), r(exp_)
    if iva_incluido:
        # el IVA sale por diferencia del bruto redondeado: redondear base e IVA
        # por separado podía dar 1 Gs más que el total (cantidades con decimales)
        i10, i5 = r(r(b10) - g10), r(r(b5) - g5)
        tot = r(b10) + r(b5) + ex + exp_
    else:
        i10, i5 = r(i10), r(i5)
        tot = g10 + g5 + ex + exp_
    return {"gravado_10": g10, "iva_10": i10, "gravado_5": g5, "iva_5": i5,
            "exento": ex, "exportacion": exp_, "total": r(tot)}


def sugerir_cuenta(con, tipo: str, tercero_id: int | None,
                   items: list | None = None, texto: str = "", rubro: str | None = None) -> str:
    """Devuelve el código de cuenta de ingreso/gasto sugerido para la factura
    (ver `sugerir_cuenta_detalle`)."""
    return sugerir_cuenta_detalle(con, tipo, tercero_id, items, texto, rubro)[0]


# palabras que aparecen en cualquier factura y no dicen nada del gasto
_PALABRAS_VACIAS = {
    "factura", "total", "contado", "credito", "gravado", "gravada", "gravadas", "exenta",
    "exentas", "exento", "segun", "unidad", "unid", "cantidad", "precio", "importe",
    "varios", "otros", "para", "con", "del", "los", "las", "por", "sociedad", "anonima",
    "item", "items", "detalle", "venta", "compra", "pago", "servicio", "servicios",
    # nombres de empresa genéricos: "Comercial X" y "Comercial Y" no venden lo mismo
    "comercial", "comercializadora", "distribuidora", "importadora", "exportadora",
    "empresa", "grupo", "paraguay", "asuncion", "central", "casa", "estacion",
}


def _palabras(texto: str) -> set[str]:
    import unicodedata
    t = unicodedata.normalize("NFKD", (texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    out = set()
    for w in re.findall(r"[a-z]{4,}", t):
        if w in _PALABRAS_VACIAS:
            continue
        out.add(w[:-1] if len(w) > 5 and w.endswith("s") else w)   # tornillos -> tornillo
    return out


def _cuenta_por_historial(con, tipo: str, palabras: set[str]) -> tuple[str, list[str]] | None:
    """La cuenta que el estudio ya usó en facturas parecidas de esta empresa.

    Compara las palabras del detalle (y del nombre del tercero) con las de las
    últimas facturas registradas; cada coincidencia vota por la cuenta de esa
    factura, pesando más las palabras raras ("gasoil") que las comunes. Solo
    sugiere si hay una ganadora clara: al menos dos facturas, o una con dos
    palabras en común, y el doble de votos que la segunda.
    """
    import math
    if not palabras:
        return None
    filas = con.execute(
        "SELECT f.id, f.cuenta, t.nombre, i.descripcion FROM factura f "
        "JOIN tercero t ON t.id = f.tercero_id "
        "LEFT JOIN factura_item i ON i.factura_id = f.id "
        "WHERE f.tipo = ? AND f.estado = 'REGISTRADA' AND f.cuenta IS NOT NULL "
        "ORDER BY f.id DESC LIMIT 3000", (tipo,)).fetchall()
    facturas: dict[int, dict] = {}
    for r in filas:
        f = facturas.setdefault(r["id"], {"cuenta": r["cuenta"], "palabras": _palabras(r["nombre"])})
        f["palabras"] |= _palabras(r["descripcion"])
    if not facturas:
        return None
    df: dict[str, int] = {}
    for f in facturas.values():
        for w in f["palabras"] & palabras:
            df[w] = df.get(w, 0) + 1
    n = len(facturas)
    votos: dict[str, float] = {}
    apoyo: dict[str, list[int]] = {}
    comunes: dict[str, set[str]] = {}
    for f in facturas.values():
        comun = f["palabras"] & palabras
        if not comun:
            continue
        c = f["cuenta"]
        votos[c] = votos.get(c, 0) + sum(math.log(1 + n / df[w]) for w in comun)
        apoyo.setdefault(c, []).append(len(comun))
        comunes.setdefault(c, set()).update(comun)
    if not votos:
        return None
    orden = sorted(votos, key=votos.get, reverse=True)
    mejor = orden[0]
    segundo = votos[orden[1]] if len(orden) > 1 else 0
    firme = len(apoyo[mejor]) >= 2 or max(apoyo[mejor]) >= 2
    if not firme or votos[mejor] < 2 * segundo:
        return None
    return mejor, sorted(comunes[mejor])[:3]


def sugerir_cuenta_detalle(con, tipo: str, tercero_id: int | None,
                           items: list | None = None, texto: str = "", rubro: str | None = None,
                           cuenta_ia: str | None = None) -> tuple[str, str]:
    """Cuenta de ingreso/gasto sugerida para la factura y por qué se eligió.

    Cascada (gana la primera que da una cuenta válida):
      1. la cuenta que se usó la última vez con este tercero;
      2. la que el estudio usó en facturas parecidas de esta empresa (historial);
      3. la que eligió la IA del plan de cuentas (`cuenta_ia`);
      4. el rubro que clasificó la IA;
      5. una regla por palabra clave;
      6. la cuenta por defecto del tipo.
    """
    tipo = tipo.upper()
    tercero_txt = "cliente" if tipo == "VENTA" else "proveedor"

    def _valida(codigo):
        """Activa, imputable, no reservada y de la naturaleza que corresponde."""
        if not codigo or codigo in CUENTAS_RESERVADAS:
            return False
        r = con.execute("SELECT naturaleza, imputable FROM cuenta WHERE codigo = ? AND activa = 1",
                        (codigo,)).fetchone()
        if not r or not r["imputable"]:
            return False
        return r["naturaleza"] == "INGRESO" if tipo == "VENTA" else \
            r["naturaleza"] in ("GASTO", "ACTIVO", "PASIVO")

    def _activa(codigo):
        return codigo and con.execute(
            "SELECT 1 FROM cuenta WHERE codigo = ? AND activa = 1", (codigo,)).fetchone()

    if tercero_id:
        t = con.execute("SELECT cuenta_resultado, nombre FROM tercero WHERE id = ?",
                        (tercero_id,)).fetchone()
        if t and t["cuenta_resultado"] and _activa(t["cuenta_resultado"]):
            return t["cuenta_resultado"], f"la que usaste la última vez con este {tercero_txt}"
        if t:
            texto = f"{t['nombre']} {texto}"

    detalle = " ".join(
        str((it.get("descripcion") if isinstance(it, dict) else getattr(it, "descripcion", "")) or "")
        for it in (items or []))

    hist = _cuenta_por_historial(con, tipo, _palabras(f"{texto} {detalle}"))
    if hist and _valida(hist[0]):
        return hist[0], "la que usaste en facturas parecidas (" + ", ".join(hist[1]) + ")"

    if cuenta_ia and _valida(cuenta_ia):
        return cuenta_ia, "la eligió la IA según el detalle de la factura"

    # el rubro que da la IA es desde la óptica del EMISOR; si contradice el tipo
    # de esta factura (venta_* en una compra, o al revés) se ignora
    rubro = (rubro or "").strip().lower()
    contradice = (tipo == "COMPRA" and rubro.startswith("venta_")) or \
                 (tipo == "VENTA" and not rubro.startswith("venta_") and rubro not in ("", "otros"))
    cod_rubro = None if contradice else RUBRO_CUENTA.get(rubro)
    if cod_rubro and _activa(cod_rubro):
        _n = con.execute("SELECT naturaleza FROM cuenta WHERE codigo = ?", (cod_rubro,)).fetchone()
        if _n and ((tipo == "VENTA") == (_n["naturaleza"] == "INGRESO")):
            return cod_rubro, f"rubro detectado por la IA ({rubro.replace('_', ' ')})"

    blob = f"{texto} {detalle}".lower()
    for rtipo, patron, codigo in REGLAS_CUENTA:
        if rtipo == tipo and re.search(patron, blob) and _activa(codigo):
            return codigo, "por una palabra del detalle"
    return (CUENTA_VENTA_DEF if tipo == "VENTA" else CUENTA_COMPRA_DEF), \
        "cuenta por defecto: revisala"


def _tercero(con, tercero_id, tipo):
    t = con.execute("SELECT * FROM tercero WHERE id = ?", (tercero_id,)).fetchone()
    if t is None:
        raise ErrorFactura(f"Tercero {tercero_id} no existe")
    esperado = "CLIENTE" if tipo == "VENTA" else "PROVEEDOR"
    if t["tipo"] != esperado:
        raise ErrorFactura(f"La factura de {tipo.lower()} necesita un {esperado.lower()}")
    return t


def _limpiar_documento_huerfano(con, tercero_id: int, numero: str, sentido: str,
                                commit: bool = True) -> None:
    """Borra un documento que quedó a medio registrar (sin factura ni cobros).

    Puede pasar si una carga anterior falló después de crear el documento pero
    antes de crear la factura. Ese documento bloqueaba volver a intentar por el
    índice único (tercero, sentido, numero). Sólo se borra si está totalmente
    huérfano; si ya tiene factura o movimientos de cobro/pago, no se toca.

    `commit=False` cuando el llamador (p. ej. `registrar()`) necesita que esta
    limpieza forme parte de su propia transacción: un commit acá adentro la
    dejaría irreversible aunque el resto de `registrar()` fallara después.
    """
    # Solo los que dejó una factura a medias: asiento ajeno (el de la factura,
    # asiento_auto=0). Un documento cargado a mano en cartera (con su propio
    # asiento o sin asiento, p. ej. un saldo inicial) no se toca nunca: antes se
    # borraba con su asiento si alguien cargaba una factura con el mismo número.
    docs = con.execute(
        "SELECT id, asiento_id FROM documento WHERE tercero_id = ? AND sentido = ? "
        "AND numero = ? AND asiento_auto = 0 AND asiento_id IS NOT NULL",
        (tercero_id, sentido, numero),
    ).fetchall()
    for d in docs:
        tiene_factura = con.execute(
            "SELECT 1 FROM factura WHERE documento_id = ?", (d["id"],)).fetchone()
        tiene_aplicacion = con.execute(
            "SELECT 1 FROM aplicacion WHERE documento_id = ?", (d["id"],)).fetchone()
        if tiene_factura or tiene_aplicacion:
            continue
        con.execute("DELETE FROM documento WHERE id = ?", (d["id"],))
        if d["asiento_id"]:
            try:
                asientos.eliminar_huerfano(con, d["asiento_id"], usuario="sistema",
                                           commit=False)
            except Exception:  # noqa: BLE001
                pass
    if commit:
        con.commit()


def registrar(con: sqlite3.Connection, tipo: str, tercero_id: int, numero: str, fecha: str,
              items: list[Item | dict], *, timbrado: str | None = None,
              condicion: str = "CONTADO", cuenta: str | None = None,
              pagar_inmediato: bool | None = None, cuenta_tesoreria: str = "5720",
              emitir_de: bool = False, origen: str = "MANUAL", imagen: str | None = None,
              subtipo: str = "LOCAL", autoliquidar_iva: bool = False,
              centro_costo: str | None = None, retener_inr: bool = False,
              tasa_inr: float | None = None, cdc: str | None = None,
              usuario: str = "sistema", commit: bool = True) -> int:
    """Registra una factura de compra o venta (asiento, documento, ítems y, si es
    al contado, el pago/cobro) en una sola transacción.

    `retener_inr` (solo SERVICIO_EXTERIOR): el pagador local actúa como agente de
    retención del INR cuando NO interviene un banco/procesadora como agente de
    percepción (Ley 6380 arts. 73, 75, 77; Manual Maestro v3, B3). Tasa efectiva
    `tasa_inr` (por defecto `py_servext_inr_tasa` = 4,5 %: 15 % sobre una renta
    neta presunta del 30 %; 15 % para servicios sin presunción reducida). Se
    retiene al pagar: en una factura al contado va en el mismo pago (cuenta 4753
    y comprobante de retención); en crédito se carga al registrar el pago.
    """
    tipo = tipo.upper()
    if tipo not in ("COMPRA", "VENTA"):
        raise ErrorFactura(f"Tipo inválido: {tipo}")
    condicion = condicion.upper()
    subtipo = (subtipo or "LOCAL").upper()
    if subtipo not in ("LOCAL", "IMPORTACION", "SERVICIO_EXTERIOR"):
        raise ErrorFactura(f"Subtipo inválido: {subtipo}")
    if tipo == "VENTA" and subtipo != "LOCAL":
        raise ErrorFactura("Una venta no puede tener subtipo distinto de LOCAL")
    items = [Item(**it) if isinstance(it, dict) else it for it in items]
    if not items:
        raise ErrorFactura("La factura no tiene ítems")
    try:
        date.fromisoformat(fecha)
    except ValueError as e:
        raise ErrorFactura(f"Fecha inválida: {fecha}") from e
    _verificar_periodo(con, fecha, "cargar", iva=True)

    t = _tercero(con, tercero_id, tipo)
    if subtipo == "SERVICIO_EXTERIOR" and not t["es_exterior"]:
        raise ErrorFactura("El proveedor debe estar marcado como 'del exterior' para este subtipo")
    dec = _dec(con)
    # el proveedor del exterior no factura con IVA incluido: precio_unitario ya
    # es la base y el IVA autoliquidado se suma aparte (ver calcular_totales)
    iva_incluido = subtipo != "SERVICIO_EXTERIOR"
    tot = calcular_totales(items, dec, iva_incluido=iva_incluido)
    if tot["total"] <= 0:
        raise ErrorFactura("El total de la factura debe ser positivo")
    cdc = "".join(ch for ch in str(cdc or "") if ch.isdigit()) or None
    if cdc:
        from .facturacion_electronica import validar_cdc
        if not validar_cdc(cdc):
            raise ErrorFactura("El CDC no es válido (44 dígitos con su dígito verificador)")
        dup = con.execute("SELECT numero FROM factura WHERE cdc = ? AND estado != 'ANULADA'",
                          (cdc,)).fetchone()
        if dup:
            # un comprobante electrónico ya está en la base de la DNIT: cargarlo dos
            # veces duplica la compra/venta en el registro RG 90/2021
            raise ErrorFactura(f"Ese comprobante electrónico ya está cargado (factura {dup['numero']})")
    if retener_inr and subtipo != "SERVICIO_EXTERIOR":
        raise ErrorFactura("La retención de INR solo corresponde a servicios del exterior")
    if retener_inr and not (pagar_inmediato if pagar_inmediato is not None
                            else condicion == "CONTADO"):
        raise ErrorFactura("La retención de INR se practica al pagar: con la factura a crédito, "
                           "cargá la retención de renta al registrar el pago")
    if subtipo == "SERVICIO_EXTERIOR" and not autoliquidar_iva and (tot["iva_10"] or tot["iva_5"]):
        raise ErrorFactura(
            "Los ítems tienen IVA pero 'autoliquidar_iva' no está marcado: sin la "
            "autofactura no hay crédito fiscal que tomar — cargá los ítems con "
            "iva_tasa=0, o marcá autoliquidar_iva si corresponde autofacturar")

    cuenta = cuenta or sugerir_cuenta(con, tipo, tercero_id, items)
    if cuenta in CUENTAS_RESERVADAS:
        raise ErrorFactura(f"La cuenta {cuenta} es una pata fija del asiento; elegí otra cuenta de ingreso/gasto")
    cta = con.execute("SELECT imputable FROM cuenta WHERE codigo = ? AND activa = 1", (cuenta,)).fetchone()
    if cta is None:
        raise ErrorFactura(f"La cuenta {cuenta} no existe o está inactiva")
    if not cta["imputable"]:
        raise ErrorFactura(f"La cuenta {cuenta} es un título (no admite movimientos); elegí una subcuenta")
    try:
        centro_costo = centros.validar(con, centro_costo)
    except centros.ErrorCentro as e:
        raise ErrorFactura(str(e)) from e

    # el "gravado" incluye exportacion (tasa 0% que SÍ integra el asiento, a
    # diferencia de exento): sin sumarla acá el asiento queda descuadrado en
    # cuanto hay un ítem de exportación
    base = round(tot["gravado_10"] + tot["gravado_5"] + tot["exento"] + tot["exportacion"], dec)
    iva = round(tot["iva_10"] + tot["iva_5"], dec)
    concepto = f"Factura {tipo.lower()} {numero} - {t['nombre']}"
    if cdc:
        concepto += f" (CDC …{cdc[-8:]})"           # glosa con referencia al DTE SIFEN

    # la cuenta de control propia del tercero (p. ej. 4310 Clientes del exterior):
    # es la misma que usa cartera al cobrar/pagar; si la factura usara siempre
    # 4300/4000, el cobro dejaba 4300 inflada y 4310 negativa
    cta_tercero = t["cuenta"] or (CUENTA_CLIENTE if tipo == "VENTA" else CUENTA_PROVEEDOR)
    if cuenta == cta_tercero:
        raise ErrorFactura(f"La cuenta {cuenta} es la del {t['tipo'].lower()}; elegí una de ingreso/gasto")
    if tipo == "VENTA":
        lineas = [Linea(cta_tercero, debe=tot["total"], detalle=t["nombre"]),
                  Linea(cuenta, haber=base, centro=centro_costo)]
        if iva:
            lineas.append(Linea(CUENTA_IVA_DEBITO, haber=iva, detalle="IVA débito fiscal"))
        sentido = "COBRAR"
    else:
        # ítems con SKU son mercadería que entra al stock: van a la cuenta de
        # existencias del producto (activo), no a `cuenta` (gasto). Antes todo
        # iba a `cuenta` y la venta posterior volvía a cargar el costo (6100)
        # contra 3000: el costo quedaba contado dos veces y 3000 en negativo.
        por_cuenta: dict[str, float] = {}
        iva_inc = subtipo != "SERVICIO_EXTERIOR"
        for it in items:
            if not it.sku:
                continue
            prod = con.execute("SELECT cuenta_existencias FROM producto WHERE sku = ?",
                               (it.sku,)).fetchone()
            if prod is None:
                raise ErrorFactura(f"No existe ningún producto con SKU {it.sku!r}")
            bruto = it.cantidad * it.precio_unitario
            b_it = bruto / (1 + it.iva_tasa) if (iva_inc and abs(it.iva_tasa) > 1e-6) else bruto
            c_exi = prod["cuenta_existencias"] or "3000"
            por_cuenta[c_exi] = por_cuenta.get(c_exi, 0) + b_it
        por_cuenta = {k: round(v, dec) for k, v in por_cuenta.items()}
        resto = round(base - sum(por_cuenta.values()), dec)
        if por_cuenta and not any(not it.sku for it in items) and resto:
            # todo es mercadería: la diferencia de redondeo va al stock
            k = next(iter(por_cuenta))
            por_cuenta[k] = round(por_cuenta[k] + resto, dec)
            resto = 0
        lineas = [Linea(c, debe=v, detalle="Mercadería a stock") for c, v in por_cuenta.items() if v]
        if resto:
            lineas.insert(0, Linea(cuenta, debe=resto, centro=centro_costo))
        if iva:
            lineas.append(Linea(CUENTA_IVA_CREDITO, debe=iva, detalle="IVA crédito fiscal"))
        lineas.append(Linea(cta_tercero, haber=tot["total"], detalle=t["nombre"]))
        # autofactura de servicio del exterior (opt-in): el IVA que se autoliquida
        # es un pasivo aparte con el fisco, NO reduce lo que se le debe al
        # proveedor exterior (que nunca facturó IVA). Mecanismo estándar de
        # "reverse charge": débito y crédito de IVA se compensan en el mismo
        # asiento, y el pasivo autoliquidado queda para remitir a la SET.
        # RG 76/2020 art. 4: cuando NO hay agente de percepción bancario (pago
        # directo, sin tarjeta/procesador de pago de por medio — el único caso
        # en que corresponde este flag), "el contribuyente debe actuar como
        # agente de retención del IVA... siguiendo las normas generales
        # establecidas para el impuesto" y emitir el comprobante de retención
        # correspondiente — por eso esto SÍ pasa por retenciones.registrar()
        # (sentido PRACTICADA: la empresa es la designada agente de retención,
        # igual que el docstring de retenciones.py ya define ese sentido).
        # DUDOSO — confirmar con un contador si además corresponde retener el
        # INR (renta de no residentes, 4.5% efectivo, RG 76/2020) cuando el
        # pago NO pasa por una entidad bancaria/procesadora: no está
        # implementado (fuera de alcance de este cambio; `py_servext_inr_tasa`
        # queda como config sin usar hasta confirmarlo).
        if subtipo == "SERVICIO_EXTERIOR" and autoliquidar_iva and iva > 0:
            cta_auto = config.get(con, "servext_cuenta_ret_iva", "4754")
            lineas.append(Linea(cta_auto, haber=iva, detalle="IVA autoliquidado — servicio del exterior"))
        sentido = "PAGAR"

    # Una factura debe entrar entera o no entrar: asiento + documento + factura +
    # ítems + cobro/pago se registran en UNA sola transacción. Si algo falla,
    # se revierte todo (antes cada paso confirmaba solo y quedaban documentos
    # "huérfanos" que después bloqueaban volver a cargar la misma factura).
    _limpiar_documento_huerfano(con, tercero_id, numero, sentido, commit=commit)
    if pagar_inmediato is None:
        pagar_inmediato = condicion == "CONTADO"
    try:
        aid = asientos.registrar(con, fecha, concepto, lineas, referencia=numero,
                                 usuario=usuario, abrir_ejercicio=True, commit=False)

        doc_id = cartera.registrar_documento(
            con, tercero_id, numero, fecha, tot["total"], sentido=sentido,
            asiento_id=aid, generar_asiento=False, usuario=usuario, commit=False)

        cur = con.execute(
            "INSERT INTO factura (tipo, tercero_id, numero, timbrado, fecha, condicion, "
            "gravado_10, iva_10, gravado_5, iva_5, exento, exportacion, subtipo, "
            "autoliquidar_iva, total, cuenta, documento_id, asiento_id, origen, imagen, "
            "centro_costo, cdc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (tipo, tercero_id, numero, timbrado, fecha, condicion,
             tot["gravado_10"], tot["iva_10"], tot["gravado_5"], tot["iva_5"], tot["exento"],
             tot["exportacion"], subtipo, int(subtipo == "SERVICIO_EXTERIOR" and autoliquidar_iva),
             tot["total"], cuenta, doc_id, aid, origen, imagen, centro_costo, cdc),
        )
        factura_id = cur.lastrowid
        if cdc:   # si el XML ya estaba en "Facturas electrónicas recibidas", vincularlo
            con.execute("UPDATE de_recibido SET factura_id = ? WHERE cdc = ? AND factura_id IS NULL",
                        (factura_id, cdc))
        # recordá la cuenta para la próxima factura de este tercero
        con.execute("UPDATE tercero SET cuenta_resultado = ? WHERE id = ?", (cuenta, tercero_id))
        con.executemany(
            "INSERT INTO factura_item (factura_id, descripcion, cantidad, precio_unitario, "
            "iva_tasa, afectacion_iva, importe) VALUES (?,?,?,?,?,?,?)",
            [(factura_id, it.descripcion, it.cantidad, it.precio_unitario, it.iva_tasa,
              _afectacion(it), round(it.cantidad * it.precio_unitario, dec)) for it in items],
        )

        if any(it.sku for it in items):
            # ítems con SKU mueven stock en la MISMA transacción que la
            # factura: antes eran dos registros paralelos que dependían de
            # la disciplina manual del usuario (facturas.py no referenciaba
            # inventario.py en ningún punto) y solo un cuadre_contable()
            # posterior detectaba el desvío, después del hecho.
            #
            # VENTA: inventario.salida() genera SU PROPIO asiento de costo
            # (Dr 6100 Costo de mercaderías vendidas / Cr 3000 Existencias),
            # una entrada independiente de la del ingreso por la venta (Dr
            # Cliente / Cr 7000) -- reconocer el ingreso y reconocer el costo
            # son dos hechos económicos distintos en un inventario perpetuo,
            # no una doble contabilización.
            #
            # COMPRA: se registra con generar_asiento=False -- el asiento de
            # la propia factura ya debitó la cuenta de existencias del
            # producto por la base de estos ítems. Acá solo se actualiza
            # cantidad/costo de stock (kardex, lotes FIFO) para que las
            # próximas salidas calculen bien el costo.
            for it in items:
                if not it.sku:
                    continue
                prod = con.execute("SELECT id FROM producto WHERE sku = ?", (it.sku,)).fetchone()
                if prod is None:
                    raise ErrorFactura(f"No existe ningún producto con SKU {it.sku!r}")
                if tipo == "VENTA":
                    inv.salida(con, prod["id"], fecha, it.cantidad,
                              concepto=f"Venta {numero}", referencia=numero,
                              usuario=usuario, commit=False)
                else:
                    costo_unit = round(it.precio_unitario / (1 + it.iva_tasa) if it.iva_tasa
                                       else it.precio_unitario, 6)
                    inv.entrada(con, prod["id"], fecha, it.cantidad, costo_unit,
                               concepto=f"Compra {numero}", referencia=numero,
                               generar_asiento=False, usuario=usuario, commit=False)

        if subtipo == "SERVICIO_EXTERIOR" and autoliquidar_iva and iva > 0:
            # deja registrada la autoliquidación como retención PRACTICADA
            # (ver comentario más arriba) — no genera asiento propio (ya está
            # en `lineas`, arriba), solo el rastro + comprobante emitible
            from . import retenciones as _ret
            tasa_ref = IVA_10 if tot["gravado_10"] >= tot["gravado_5"] else IVA_5
            _ret.registrar(con, "PRACTICADA", tercero_id, fecha, ret_iva=iva, tasa_iva=tasa_ref,
                           factura_id=factura_id, asiento_id=aid, generar_asiento=False,
                           usuario=usuario, commit=False)

        inr = 0.0
        if retener_inr:
            t_inr = tasa_inr if tasa_inr is not None else config.get_float(
                con, "py_servext_inr_tasa", 0.045)
            inr = round(tot["total"] * t_inr, dec)
        if pagar_inmediato:
            medio = "banco" if cuenta_tesoreria == "5720" else "caja"
            cartera.aplicar(con, doc_id, tot["total"], fecha, medio=medio,
                            cuenta_tesoreria=cuenta_tesoreria, usuario=usuario, commit=False,
                            retencion_renta=inr, nota=_NOTA_CONTADO)

        if emitir_de and tipo == "VENTA":
            de_items = [{"descripcion": it.descripcion, "cantidad": it.cantidad,
                         "precio_unitario": it.precio_unitario, "iva": it.iva_tasa}
                        for it in items]
            # el DE se genera en la MISMA transacción que la factura (antes
            # emitir comiteaba por dentro y, si después SIFEN no respondía, la
            # factura quedaba grabada sin su DE y el usuario veía un error)
            de_id = fe.emitir_desde_documento(con, doc_id, items=de_items, usuario=usuario,
                                              commit=False)
            con.execute("UPDATE factura SET de_id = ? WHERE id = ?", (de_id, factura_id))

        auditar(con, "registrar", "factura", factura_id, f"{tipo} {numero} {tot['total']}", usuario)
        if emitir_de and tipo == "VENTA" and not commit:
            # dentro de la transacción de quien llama (editar): si la SET no
            # responde, el DE queda pendiente y la operación sigue
            _transmitir_sin_frenar(con, de_id, usuario, commit=False)
        if commit:
            con.commit()
    except (asientos.ErrorAsiento, cartera.ErrorCartera, ErrorInventario) as e:
        if commit:
            con.rollback()
        raise ErrorFactura(str(e)) from e
    except Exception:
        if commit:
            con.rollback()
        raise
    if emitir_de and tipo == "VENTA" and commit:
        # la venta ya está grabada: el envío a la SET va después, fuera de la
        # transacción (no se tiene la base trabada mientras se espera a SIFEN)
        _transmitir_sin_frenar(con, de_id, usuario, commit=True)
    return factura_id


def _transmitir_sin_frenar(con, de_id: int, usuario: str, *, commit: bool) -> None:
    """Envía el DE; si la SET no responde queda pendiente (fe.DEPendiente) y
    se reintenta luego. Un rechazo queda registrado en el DE.

    Ya comiteada la factura (commit=True), cualquier otro error del envío
    tampoco se propaga: la venta está grabada y devolver un error haría que
    el usuario la vuelva a cargar. Queda en la auditoría y el DE sigue para
    transmitir a mano desde Factura electrónica."""
    try:
        fe.transmitir(con, de_id, usuario=usuario, commit=commit)
    except fe.DEPendiente:
        pass
    except fe.ErrorFE as ex:
        if not commit:
            raise
        auditar(con, "transmitir_error", "documento_electronico", de_id, str(ex)[:500], usuario)
        con.commit()


def obtener(con: sqlite3.Connection, factura_id: int) -> dict:
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    t = con.execute("SELECT nombre, nif FROM tercero WHERE id = ?", (f["tercero_id"],)).fetchone()
    items = con.execute("SELECT descripcion, cantidad, precio_unitario, iva_tasa, afectacion_iva, importe "
                        "FROM factura_item WHERE factura_id = ? ORDER BY id", (factura_id,)).fetchall()
    pend = con.execute(
        "SELECT d.importe - COALESCE((SELECT SUM(importe) FROM aplicacion WHERE documento_id=d.id),0) AS p, "
        "d.estado FROM documento d WHERE d.id = ?", (f["documento_id"],)).fetchone()
    return {**dict(f), "tercero": t["nombre"], "tercero_nif": t["nif"],
            "items": [dict(i) for i in items],
            "pendiente": round(pend["p"], 2) if pend else None,
            "estado_cobro": pend["estado"] if pend else None}


def listar(con: sqlite3.Connection, tipo: str | None = None, desde: str | None = None,
           hasta: str | None = None, *, orden: str = "asc") -> list[dict]:
    """Lista las facturas ordenadas por fecha (cronológico, como un libro).
    `orden='desc'` para ver primero las más recientes."""
    sql = ("SELECT f.id, f.tipo, f.numero, f.fecha, f.condicion, f.total, f.iva_10, f.iva_5, "
           "f.estado, f.origen, f.de_id, f.cuenta, f.centro_costo, f.imagen, f.cdc, "
           "t.nombre AS tercero "
           "FROM factura f JOIN tercero t ON t.id = f.tercero_id WHERE 1=1")
    params: list = []
    if tipo:
        sql += " AND f.tipo = ?"; params.append(tipo.upper())
    if desde:
        sql += " AND f.fecha >= ?"; params.append(desde)
    if hasta:
        sql += " AND f.fecha <= ?"; params.append(hasta)
    dir_ = "DESC" if str(orden).lower().startswith("desc") else "ASC"
    sql += f" ORDER BY f.fecha {dir_}, f.numero {dir_}, f.id {dir_}"
    return [dict(r) for r in con.execute(sql, params)]


def _verificar_periodo(con, fecha: str, que: str, iva: bool = True) -> None:
    """Ejercicio cerrado o IVA del mes confirmado -> no se modifica (ErrorFactura)."""
    try:
        asientos.verificar_ejercicio_abierto(con, fecha, que)
        if iva:
            asientos.verificar_iva_abierto(con, fecha, que)
    except asientos.ErrorAsiento as e:
        raise ErrorFactura(str(e)) from e


def anular(con: sqlite3.Connection, factura_id: int, fecha: str | None = None,
           usuario: str = "sistema") -> None:
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    if f["estado"] == "ANULADA":
        raise ErrorFactura("La factura ya está anulada")
    _verificar_periodo(con, f["fecha"], "anular")
    if _aplicaciones_manuales(con, f["documento_id"]):
        raise ErrorFactura("No se puede anular: la factura tiene cobros/pagos cargados a mano")
    if con.execute("SELECT 1 FROM movimiento_stock WHERE referencia = ?", (f["numero"],)).fetchone():
        # anular() revierte el ASIENTO (partida doble), pero no hay una forma
        # segura de revertir automáticamente el movimiento físico de stock: en
        # una VENTA, el costo se calculó con el promedio/lote vigente en ese
        # momento (no necesariamente el de ahora); en una COMPRA, ese stock
        # puede haberse vendido ya. Se pide revertirlo a mano con un ajuste de
        # inventario antes de anular, en vez de intentar una reversión
        # automática que podría quedar mal calculada o fallar a mitad de camino.
        raise ErrorFactura(
            "La factura movió stock de inventario (ítems con SKU); revertí ese movimiento a mano "
            "con un ajuste de inventario antes de anularla")
    from . import retenciones as _ret
    try:
        # retenciones asociadas (p. ej. la autofactura de un servicio del
        # exterior) primero, para no dejar el pasivo 4754 huérfano y vivo
        for r in con.execute(
                "SELECT id FROM retencion WHERE factura_id = ? AND estado = 'REGISTRADA'",
                (factura_id,)).fetchall():
            _ret.anular(con, r["id"], fecha, usuario=usuario, commit=False)
        # revertir el pago automático de CONTADO, si lo hubo
        for aid in _limpiar_aplicaciones_auto(con, f["documento_id"]):
            asientos.anular(con, aid, fecha, usuario=usuario, commit=False)
        if f["asiento_id"]:
            asientos.anular(con, f["asiento_id"], fecha, usuario=usuario, commit=False)
        con.execute("UPDATE documento SET estado = 'ANULADO' WHERE id = ?", (f["documento_id"],))
        con.execute("UPDATE factura SET estado = 'ANULADA' WHERE id = ?", (factura_id,))
        auditar(con, "anular", "factura", factura_id, f["numero"], usuario)
        con.commit()
    except (asientos.ErrorAsiento, cartera.ErrorCartera, _ret.ErrorRetencion) as e:
        con.rollback()
        raise ErrorFactura(str(e)) from e
    except Exception:
        con.rollback()
        raise


# nota con la que se marca el pago inmediato que genera una factura CONTADO,
# para distinguirlo de un cobro/pago que el usuario carga a mano
_NOTA_CONTADO = "Pago inmediato (CONTADO)"


def _aplicaciones_manuales(con, documento_id) -> bool:
    """¿El documento tiene cobros/pagos cargados a mano (no el automático de CONTADO)?"""
    return con.execute(
        "SELECT 1 FROM aplicacion WHERE documento_id = ? "
        "AND COALESCE(nota, '') <> ?", (documento_id, _NOTA_CONTADO)).fetchone() is not None


def _limpiar_aplicaciones_auto(con, documento_id) -> set[int]:
    """Borra el pago inmediato de CONTADO del documento y devuelve los ids de sus
    asientos para que el que llama los elimine/anule."""
    aids = set()
    for a in con.execute(
            "SELECT id, asiento_id FROM aplicacion WHERE documento_id = ? AND nota = ?",
            (documento_id, _NOTA_CONTADO)).fetchall():
        if a["asiento_id"]:
            aids.add(a["asiento_id"])
    con.execute("DELETE FROM aplicacion WHERE documento_id = ? AND nota = ?",
                (documento_id, _NOTA_CONTADO))
    return aids


def _sin_movimientos(con, f) -> None:
    if f["estado"] == "ANULADA":
        raise ErrorFactura("La factura está anulada")
    if f["subtipo"] != "LOCAL":
        raise ErrorFactura(
            "La factura es de importación o servicio del exterior; anulala "
            "(contabilidad.importaciones.anular / facturas.anular) en vez de editarla o borrarla")
    if f["de_id"]:
        raise ErrorFactura("La factura ya tiene documento electrónico emitido; anulala y emití una nueva")
    if _aplicaciones_manuales(con, f["documento_id"]):
        raise ErrorFactura("La factura tiene cobros/pagos cargados a mano; quitalos antes de editar o borrar")
    if con.execute("SELECT 1 FROM retencion WHERE factura_id = ? OR documento_id = ?",
                   (f["id"], f["documento_id"])).fetchone():
        raise ErrorFactura("La factura tiene retenciones asociadas; anulalas antes de editar o borrar")
    if con.execute("SELECT 1 FROM nota WHERE factura_id = ?", (f["id"],)).fetchone():
        raise ErrorFactura("La factura tiene notas de crédito/débito asociadas; anulalas primero")
    if con.execute("SELECT 1 FROM movimiento_stock WHERE referencia = ?", (f["numero"],)).fetchone():
        raise ErrorFactura(
            "La factura movió stock de inventario (ítems con SKU); revertí ese movimiento a mano "
            "con un ajuste de inventario antes de editarla o borrarla")


def asignar_centro(con: sqlite3.Connection, factura_id: int, centro_costo: str | None,
                   usuario: str = "sistema") -> None:
    """Cambia (o quita, con None) el centro de costo de una factura ya
    registrada. Como reimputar(), solo toca la línea de ingreso/gasto: sirve
    aunque tenga cobros o pagos."""
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    if f["estado"] == "ANULADA":
        raise ErrorFactura("La factura está anulada")
    _verificar_periodo(con, f["fecha"], "cambiar el centro de costo de", iva=False)
    try:
        centro_costo = centros.validar(con, centro_costo)
    except centros.ErrorCentro as e:
        raise ErrorFactura(str(e)) from e
    if centro_costo == f["centro_costo"]:
        return
    n = con.execute("UPDATE movimiento SET centro_costo = ? WHERE asiento_id = ? AND cuenta = ?",
                    (centro_costo, f["asiento_id"], f["cuenta"])).rowcount
    if not n:
        raise ErrorFactura("No se encontró la línea contable de la factura")
    con.execute("UPDATE factura SET centro_costo = ? WHERE id = ?", (centro_costo, factura_id))
    auditar(con, "centro", "factura", factura_id, f"{f['centro_costo']} -> {centro_costo}", usuario)
    con.commit()


def reimputar(con: sqlite3.Connection, factura_id: int, cuenta: str,
              usuario: str = "sistema") -> None:
    """Cambia la cuenta de ingreso/gasto de una factura ya registrada.

    Solo toca la línea de resultado del asiento (no el cliente/proveedor ni el
    IVA), así que funciona aunque la factura ya tenga cobros o pagos aplicados.
    """
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    if f["estado"] == "ANULADA":
        raise ErrorFactura("La factura está anulada")
    _verificar_periodo(con, f["fecha"], "reimputar", iva=False)   # no toca el IVA
    if cuenta in CUENTAS_RESERVADAS:
        raise ErrorFactura(f"La cuenta {cuenta} es una pata fija del asiento; elegí otra")
    cta = con.execute("SELECT imputable FROM cuenta WHERE codigo = ? AND activa = 1", (cuenta,)).fetchone()
    if cta is None:
        raise ErrorFactura(f"La cuenta {cuenta} no existe o está inactiva")
    if not cta["imputable"]:
        raise ErrorFactura(f"La cuenta {cuenta} es un título; elegí una subcuenta")
    if cuenta == f["cuenta"]:
        return
    n = con.execute("UPDATE movimiento SET cuenta = ? WHERE asiento_id = ? AND cuenta = ?",
                    (cuenta, f["asiento_id"], f["cuenta"])).rowcount
    if not n:
        raise ErrorFactura("No se encontró la línea contable a reimputar")
    con.execute("UPDATE factura SET cuenta = ? WHERE id = ?", (cuenta, factura_id))
    con.execute("UPDATE tercero SET cuenta_resultado = ? WHERE id = ?", (cuenta, f["tercero_id"]))
    auditar(con, "reimputar", "factura", factura_id, f"{f['cuenta']} -> {cuenta}", usuario)
    con.commit()


def eliminar(con: sqlite3.Connection, factura_id: int, usuario: str = "sistema",
            commit: bool = True, reabrir_borrador: bool = True) -> None:
    """Borra una factura sin movimientos (sin cobros/pagos ni e-factura) y su asiento."""
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    _verificar_periodo(con, f["fecha"], "borrar o editar")
    _sin_movimientos(con, f)
    # el asiento puede estar referenciado desde la factura, desde el documento y
    # desde el pago automático de CONTADO; juntamos todos los ids para no dejar
    # ninguno huérfano
    aids = _limpiar_aplicaciones_auto(con, f["documento_id"])
    if f["asiento_id"]:
        aids.add(f["asiento_id"])
    doc = con.execute("SELECT asiento_id FROM documento WHERE id = ?", (f["documento_id"],)).fetchone()
    if doc and doc["asiento_id"]:
        aids.add(doc["asiento_id"])
    con.execute("DELETE FROM factura_item WHERE factura_id = ?", (factura_id,))
    # el XML recibido se conserva; solo deja de apuntar a la compra borrada
    con.execute("UPDATE de_recibido SET factura_id = NULL WHERE factura_id = ?", (factura_id,))
    # la lectura de la bandeja de la que salió esta factura (FK borrador_factura
    # -> factura: sin esto el DELETE fallaba con error 500). Al borrar, la lectura
    # vuelve a la bandeja para revisarla de nuevo; al editar, `editar` la vuelve
    # a vincular a la factura nueva.
    con.execute("UPDATE borrador_factura SET factura_id = NULL"
                + (", estado = 'LISTO'" if reabrir_borrador else "")
                + " WHERE factura_id = ?", (factura_id,))
    con.execute("DELETE FROM factura WHERE id = ?", (factura_id,))
    con.execute("DELETE FROM documento WHERE id = ?", (f["documento_id"],))
    for aid in aids:
        con.execute("DELETE FROM movimiento WHERE asiento_id = ?", (aid,))
        con.execute("DELETE FROM asiento WHERE id = ?", (aid,))
    auditar(con, "eliminar", "factura", factura_id, f"{f['tipo']} {f['numero']}", usuario)
    if commit:
        con.commit()


def editar(con: sqlite3.Connection, factura_id: int, *, tercero_id: int, numero: str,
           fecha: str, items: list[Item | dict], timbrado: str | None = None,
           condicion: str = "CONTADO", cuenta: str | None = None,
           emitir_de: bool = False, centro_costo: str | None = "",
           usuario: str = "sistema") -> int:
    """Reemplaza una factura sin movimientos: la borra y la vuelve a registrar,
    las dos cosas en UNA sola transacción (si falla el alta, la baja se revierte
    y la factura original queda intacta; antes, un fallo acá perdía la factura)."""
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    _verificar_periodo(con, f["fecha"], "editar")
    _verificar_periodo(con, fecha, "editar")
    _sin_movimientos(con, f)
    tipo, origen, imagen, subtipo = f["tipo"], f["origen"], f["imagen"], f["subtipo"]
    cuenta = cuenta or f["cuenta"]
    if centro_costo == "":          # no vino: se conserva el que tenía
        centro_costo = f["centro_costo"]
    try:
        borradores = [r["id"] for r in con.execute(
            "SELECT id FROM borrador_factura WHERE factura_id = ?", (factura_id,)).fetchall()]
        eliminar(con, factura_id, usuario=usuario, commit=False, reabrir_borrador=False)
        nuevo_id = registrar(con, tipo, tercero_id, numero, fecha, items, timbrado=timbrado,
                             condicion=condicion, cuenta=cuenta, emitir_de=emitir_de,
                             origen=origen, imagen=imagen, subtipo=subtipo,
                             centro_costo=centro_costo, usuario=usuario, commit=False)
        for bid in borradores:
            con.execute("UPDATE borrador_factura SET factura_id = ? WHERE id = ?", (nuevo_id, bid))
        con.commit()
    except (asientos.ErrorAsiento, cartera.ErrorCartera) as e:
        con.rollback()
        raise ErrorFactura(str(e)) from e
    except Exception:
        con.rollback()
        raise
    return nuevo_id


def candidatas_exportacion_a_revisar(con: sqlite3.Connection, desde: str | None = None,
                                     hasta: str | None = None) -> list[dict]:
    """Facturas de VENTA con algún importe 'exento', para que el contador revise
    a mano si alguna era en realidad una exportación (tasa 0%, preserva crédito)
    — no se reclasifica nada automáticamente: cambiaría el prorrateo de un
    período que ya pudo haberse presentado."""
    sql = ("SELECT f.id, f.numero, f.fecha, f.exento, t.nombre AS tercero "
           "FROM factura f JOIN tercero t ON t.id = f.tercero_id "
           "WHERE f.tipo = 'VENTA' AND f.exento > 0 AND f.estado = 'REGISTRADA'")
    params: list = []
    if desde:
        sql += " AND f.fecha >= ?"; params.append(desde)
    if hasta:
        sql += " AND f.fecha <= ?"; params.append(hasta)
    sql += " ORDER BY f.fecha"
    return [dict(r) for r in con.execute(sql, params)]
