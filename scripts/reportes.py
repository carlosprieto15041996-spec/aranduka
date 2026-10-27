"""Reportes por consola.

Uso (con `--empresa <slug>` antes del comando se lee la base de esa empresa,
p. ej. la de `scripts.demo`):
    python -m scripts.reportes balance-comprobacion [desde] [hasta]
    python -m scripts.reportes balance-general [hasta]
    python -m scripts.reportes estado-resultados [desde] [hasta]
    python -m scripts.reportes mayor <cuenta> [desde] [hasta]
    python -m scripts.reportes plan
    python -m scripts.reportes terceros [CLIENTE|PROVEEDOR]
    python -m scripts.reportes estado-cuenta <tercero_id>
    python -m scripts.reportes pendientes [COBRAR|PAGAR]
    python -m scripts.reportes vencidos [COBRAR|PAGAR] [dias_aviso]
    python -m scripts.reportes aging <COBRAR|PAGAR>
    python -m scripts.reportes bancos
    python -m scripts.reportes conciliacion <cuenta_bancaria_id> [hasta]
    python -m scripts.reportes sugerencias <cuenta_bancaria_id> [dias]
    python -m scripts.reportes existencias [a_fecha]
    python -m scripts.reportes kardex <producto_id> [desde] [hasta]
    python -m scripts.reportes stock-minimo
    python -m scripts.reportes empleados
    python -m scripts.reportes recibo <nomina_id>
    python -m scripts.reportes libro-sueldos <YYYY-MM>
    python -m scripts.reportes planilla-ips <YYYY-MM>
    python -m scripts.reportes parametros
    python -m scripts.reportes ruc <numero>
    python -m scripts.reportes facturas-e [ESTADO]
    python -m scripts.reportes kude <de_id>
    python -m scripts.reportes integraciones
    python -m scripts.reportes eventos-integracion [slug] [ESTADO]
    python -m scripts.reportes procesar-integraciones [slug]
    python -m scripts.reportes usuarios
    python -m scripts.reportes crear-usuario <usuario> <nombre> <ROL> <clave>
    python -m scripts.reportes roles
    python -m scripts.reportes auditoria [entidad] [limite]
    python -m scripts.reportes verificar-auditoria
    python -m scripts.reportes backups
    python -m scripts.reportes backup [etiqueta]
    python -m scripts.reportes cierre <anio>
    python -m scripts.reportes regularizar <anio>
    python -m scripts.reportes cerrar-ejercicio <anio>
    python -m scripts.reportes libro-iva-ventas [desde] [hasta]
    python -m scripts.reportes libro-iva-compras [desde] [hasta]
    python -m scripts.reportes resumen-iva [desde] [hasta]
    python -m scripts.reportes declaracion-iva <YYYY-MM> [saldo_favor_anterior]
    python -m scripts.reportes flujo-caja [desde] [hasta]
    python -m scripts.reportes libro-diario [desde] [hasta]
    python -m scripts.reportes vacaciones <empleado_id> <desde> <hasta> <fecha_pago>
    python -m scripts.reportes liquidacion <empleado_id> <fecha_egreso> <DESPIDO|RENUNCIA|MUTUO|FIN_CONTRATO>
    python -m scripts.reportes irp-anual <empleado_id> <anio> [gastos_deducibles]
    python -m scripts.reportes centros
    python -m scripts.reportes crear-centro <codigo> <nombre...>
    python -m scripts.reportes resultado-centros [desde] [hasta]
    python -m scripts.reportes activos [a_fecha]
    python -m scripts.reportes alta-activo <nombre> <fecha> <valor> <vida_meses> [cuenta] [contrapartida]
    python -m scripts.reportes depreciar <anio> <mes>
    python -m scripts.reportes baja-activo <activo_id> <fecha> [valor_venta]
"""
from __future__ import annotations

import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from contabilidad import (conectar, cuentas, reportes, terceros, cartera, bancos,
                          inventario, nomina, config, ruc as ruc_mod,
                          facturacion_electronica as fe, integraciones as integ,
                          seguridad, backups, cierre as cierre_mod,
                          libros_fiscales as lf, liquidaciones as liq_mod,
                          centros as centros_mod, activos as activos_mod,
                          marangatu as mg_mod)


_DECIMALES = 2   # se ajusta en main() según la moneda del sistema


def _m(x: float) -> str:
    return f"{x:>15,.{_DECIMALES}f}"


def balance_comprobacion(con, desde=None, hasta=None):
    r = reportes.balance_comprobacion(con, desde, hasta)
    print(f"{'Cuenta':<8}{'Nombre':<45}{'Debe':>14}{'Haber':>14}{'S.Deudor':>14}{'S.Acreedor':>14}")
    print("-" * 109)
    for f in r["filas"]:
        print(f"{f['cuenta']:<8}{f['nombre'][:44]:<45}{_m(f['debe'])}{_m(f['haber'])}"
              f"{_m(f['saldo_deudor'])}{_m(f['saldo_acreedor'])}")
    print("-" * 109)
    print(f"{'':<53}{_m(r['total_debe'])}{_m(r['total_haber'])}"
          f"{_m(r['total_saldo_deudor'])}{_m(r['total_saldo_acreedor'])}")
    print(f"\nCuadra: {'SÍ' if r['cuadra'] else 'NO'}")


def estado_resultados(con, desde=None, hasta=None):
    r = reportes.estado_resultados(con, desde, hasta, sin_regularizacion=True)
    print("INGRESOS")
    for i in r["ingresos"]:
        print(f"  {i['cuenta']:<8}{i['nombre'][:44]:<45}{_m(i['importe'])}")
    print(f"  {'':<53}{_m(r['total_ingresos'])}")
    print("GASTOS")
    for g in r["gastos"]:
        print(f"  {g['cuenta']:<8}{g['nombre'][:44]:<45}{_m(g['importe'])}")
    print(f"  {'':<53}{_m(r['total_gastos'])}")
    print("-" * 66)
    print(f"  {'RESULTADO DEL EJERCICIO':<53}{_m(r['resultado'])}")


def balance_general(con, hasta=None):
    r = reportes.balance_general(con, hasta)
    print("ACTIVO")
    for a in r["activo"]:
        print(f"  {a['cuenta']:<8}{a['nombre'][:44]:<45}{_m(a['importe'])}")
    print(f"  {'TOTAL ACTIVO':<53}{_m(r['total_activo'])}")
    print("\nPASIVO")
    for p in r["pasivo"]:
        print(f"  {p['cuenta']:<8}{p['nombre'][:44]:<45}{_m(p['importe'])}")
    print(f"  {'TOTAL PASIVO':<53}{_m(r['total_pasivo'])}")
    print("PATRIMONIO NETO")
    for p in r["patrimonio"]:
        print(f"  {p['cuenta']:<8}{p['nombre'][:44]:<45}{_m(p['importe'])}")
    print(f"  {'Resultado del ejercicio':<53}{_m(r['resultado_ejercicio'])}")
    print(f"  {'TOTAL PASIVO + PATRIMONIO':<53}{_m(r['total_pasivo_patrimonio'])}")
    print(f"\nCuadra: {'SÍ' if r['cuadra'] else 'NO'}")


def mayor(con, cuenta, desde=None, hasta=None):
    r = reportes.mayor(con, cuenta, desde, hasta)
    c = cuentas.obtener(con, cuenta)
    print(f"Mayor de {cuenta} - {c['nombre'] if c else '?'}")
    print(f"{'Fecha':<12}{'As.':>5} {'Concepto':<40}{'Debe':>14}{'Haber':>14}{'Saldo':>14}")
    print("-" * 99)
    for m in r["movimientos"]:
        print(f"{m['fecha']:<12}{m['asiento_id']:>5} {m['concepto'][:39]:<40}"
              f"{_m(m['debe'])}{_m(m['haber'])}{_m(m['saldo'])}")
    print("-" * 99)
    print(f"{'':<58}{_m(r['total_debe'])}{_m(r['total_haber'])}{_m(r['saldo'])}")


def plan(con):
    for c in cuentas.listar(con):
        marca = "" if c["imputable"] else "  [grupo]"
        print(f"{c['codigo']:<8}{c['nombre']:<50}{c['naturaleza']}{marca}")


def terceros_cmd(con, tipo=None):
    for t in terceros.listar(con, tipo):
        s = terceros.saldo(con, t["id"])
        print(f"{t['id']:>4}  {t['tipo']:<10}{t['nombre'][:40]:<42}{_m(s)}")


def estado_cuenta(con, tercero_id):
    r = terceros.estado_cuenta(con, int(tercero_id))
    t = r["tercero"]
    print(f"{t['tipo']} {t['id']} - {t['nombre']}  (NIF {t['nif'] or '-'})")
    print(f"{'Documento':<18}{'Fecha':<12}{'Vence':<12}{'Importe':>14}{'Aplicado':>14}{'Pendiente':>14}  Estado")
    print("-" * 110)
    for d in r["documentos"]:
        print(f"{d['numero']:<18}{d['fecha']:<12}{d['vencimiento']:<12}"
              f"{_m(d['importe'])}{_m(d['aplicado'])}{_m(d['pendiente'])}  {d['estado']}")
    print("-" * 110)
    print(f"{'SALDO':<56}{_m(r['saldo'])}")


def pendientes_cmd(con, sentido=None):
    filas = cartera.pendientes(con, sentido)
    print(f"{'Doc':<18}{'Tercero':<32}{'Vence':<12}{'Pendiente':>14}{'Días venc.':>12}")
    print("-" * 88)
    for p in filas:
        print(f"{p['numero']:<18}{p['tercero'][:31]:<32}{p['vencimiento']:<12}"
              f"{_m(p['pendiente'])}{p['dias_vencido']:>12}")


def vencidos_cmd(con, sentido=None, dias_aviso="0"):
    filas = cartera.vencidos(con, sentido, dias_aviso=int(dias_aviso))
    if not filas:
        print("Sin vencimientos en el umbral indicado.")
        return
    for p in filas:
        estado = "VENCIDO" if p["dias_vencido"] > 0 else "por vencer"
        print(f"[{estado:<10}] {p['numero']:<18}{p['tercero'][:30]:<32}"
              f"vence {p['vencimiento']}  {_m(p['pendiente'])}  ({p['dias_vencido']:+d} d)")


def aging_cmd(con, sentido):
    r = cartera.aging(con, sentido)
    cols = ["Al corriente", "1-30", "31-60", "61-90", "+90", "total"]
    print(f"Antigüedad de saldos - {r['sentido']} a {r['fecha']}")
    print(f"{'Tercero':<32}" + "".join(f"{c:>14}" for c in cols))
    print("-" * (32 + 14 * len(cols)))
    for f in r["filas"]:
        print(f"{f['tercero'][:31]:<32}" + "".join(_m(f[c]) for c in cols))
    print("-" * (32 + 14 * len(cols)))
    print(f"{'TOTAL':<32}" + "".join(_m(r['totales'][c]) for c in cols))


def bancos_cmd(con):
    for cb in con.execute("SELECT * FROM cuenta_bancaria ORDER BY id"):
        e = bancos.estado_conciliacion(con, cb["id"])
        print(f"{cb['id']:>4}  {cb['nombre'][:30]:<32}cuenta {cb['cuenta']:<6}"
              f"contable {_m(e['saldo_contable'])}  banco {_m(e['saldo_banco'])}"
              f"  dif {_m(e['diferencia'])}")


def conciliacion(con, cb_id, hasta=None):
    e = bancos.estado_conciliacion(con, int(cb_id), hasta)
    cb = e["cuenta_bancaria"]
    print(f"Conciliación {cb['nombre']} (cuenta {cb['cuenta']}) a {e['hasta']}")
    print(f"  Saldo contable : {_m(e['saldo_contable'])}")
    print(f"  Saldo extracto : {_m(e['saldo_banco'])}")
    print(f"  Diferencia     : {_m(e['diferencia'])}")
    print(f"  Conciliado     : {'SÍ' if e['conciliado'] else 'NO'}")
    if e["pendiente_extracto"]:
        print("\n  Pendiente en el extracto (no está en el libro):")
        for m in e["pendiente_extracto"]:
            print(f"    {m['fecha']}  {_m(m['importe'])}  {m['concepto'][:50]}")
    if e["pendiente_libro"]:
        print("\n  Pendiente en el libro (no está en el extracto):")
        for m in e["pendiente_libro"]:
            print(f"    {m['fecha']}  {_m(m['importe'])}  {m['concepto'][:50]}")


def sugerencias(con, cb_id, dias="4"):
    for s in bancos.sugerencias(con, int(cb_id), int(dias)):
        mb = s["movimiento_banco"]
        print(f"\n[extracto {mb['id']}] {mb['fecha']}  {_m(mb['importe'])}  {mb['concepto'][:50]}")
        if not s["candidatos"]:
            print("    (sin candidatos en el libro)")
        for c in s["candidatos"]:
            print(f"    -> apunte {c['id']} (asiento {c['asiento_id']})  {c['fecha']}  "
                  f"{_m(c['importe'])}  {c['concepto'][:40]}  [{c['dias']} d]")


def existencias(con, a_fecha=None):
    v = inventario.valoracion(con, a_fecha=a_fecha)
    print(f"Existencias a {v['fecha']}")
    print(f"{'SKU':<12}{'Producto':<32}{'Método':<10}{'Cantidad':>12}{'Coste medio':>14}{'Valor':>14}")
    print("-" * 94)
    for p in v["productos"]:
        print(f"{p['sku']:<12}{p['nombre'][:31]:<32}{p['metodo']:<10}"
              f"{p['cantidad']:>12,.2f}{p['coste_medio']:>14,.4f}{_m(p['valor'])}")
    print("-" * 94)
    print(f"{'TOTAL':<66}{_m(v['total'])}")
    cc = inventario.cuadre_contable(con, a_fecha=a_fecha)
    print(f"\nCuadre con la cuenta {cc['cuenta']}: inventario {_m(cc['valor_inventario'])}"
          f"  contable {_m(cc['saldo_contable'])}  ({'CUADRA' if cc['cuadra'] else 'DESCUADRE'})")


def kardex(con, producto_id, desde=None, hasta=None):
    k = inventario.kardex(con, int(producto_id), desde, hasta)
    p = k["producto"]
    print(f"Kardex {p['sku']} - {p['nombre']}  (método {p['metodo']})")
    print(f"{'Fecha':<12}{'Tipo':<10}{'Concepto':<32}{'Cantidad':>12}{'Coste u.':>12}"
          f"{'Valor':>14}{'Saldo ud.':>12}{'Saldo val.':>14}")
    print("-" * 118)
    for m in k["movimientos"]:
        print(f"{m['fecha']:<12}{m['tipo']:<10}{(m['concepto'] or '')[:31]:<32}"
              f"{m['cantidad']:>12,.2f}{m['coste_unit']:>12,.4f}{_m(m['valor'])}"
              f"{m['saldo_cantidad']:>12,.2f}{_m(m['saldo_valor'])}")
    print("-" * 118)
    print(f"{'':<66}{'':<14}{k['saldo_cantidad']:>12,.2f}{_m(k['saldo_valor'])}")


def stock_minimo(con):
    filas = inventario.bajo_minimo(con)
    if not filas:
        print("Ningún producto por debajo del mínimo.")
        return
    for p in filas:
        print(f"{p['sku']:<12}{p['nombre'][:32]:<34}stock {p['stock_cantidad']:>10,.2f}"
              f"  mínimo {p['stock_minimo']:>10,.2f}")


def empleados_cmd(con):
    for e in nomina.listar_empleados(con):
        print(f"{e['id']:>4}  {(e['ci'] or '-'):<12}{e['nombre'][:30]:<32}"
              f"{(e['cargo'] or ''):<20}{_m(e['salario_base'])}"
              f"{'  IPS' if e['aporta_ips'] else '     '}{'  IRP' if e['regimen_irp'] else ''}")


def recibo_cmd(con, nomina_id):
    r = nomina.recibo(con, int(nomina_id))
    e, n = r["empleado"], r["nomina"]
    print(f"RECIBO DE SUELDO  ·  {e['nombre']}  (CI {e['ci'] or '-'})  ·  período {n['periodo']}")
    print(f"Cargo: {e['cargo'] or '-'}   Días: {n['dias_trabajados']:g}   Estado: {n['estado']}")
    print("-" * 72)
    for grupo, etiqueta in (("DEVENGO", "DEVENGOS"), ("DEDUCCION", "DEDUCCIONES"),
                            ("APORTE_PATRONAL", "APORTES DEL EMPLEADOR")):
        gl = [l for l in r["lineas"] if l["tipo"] == grupo]
        if not gl:
            continue
        print(etiqueta)
        for l in gl:
            print(f"  {l['concepto'][:44]:<46}{_m(l['importe'])}")
    print("-" * 72)
    print(f"  {'TOTAL DEVENGADO':<46}{_m(n['total_devengado'])}")
    print(f"  {'TOTAL DEDUCCIONES':<46}{_m(n['total_deducciones'])}")
    print(f"  {'LÍQUIDO A COBRAR':<46}{_m(n['liquido'])}")
    print(f"  {'(Aporte patronal IPS)':<46}{_m(n['aporte_patronal'])}")


def libro_sueldos_cmd(con, periodo):
    ls = nomina.libro_sueldos(con, periodo)
    print(f"Libro de sueldos {periodo}")
    print(f"{'Empleado':<32}{'Devengado':>15}{'Deducciones':>15}{'Líquido':>15}{'Ap.patronal':>15}")
    print("-" * 92)
    for e in ls["empleados"]:
        print(f"{e['nombre'][:31]:<32}{_m(e['total_devengado'])}{_m(e['total_deducciones'])}"
              f"{_m(e['liquido'])}{_m(e['aporte_patronal'])}")
    print("-" * 92)
    t = ls["totales"]
    print(f"{'TOTAL':<32}{_m(t['total_devengado'])}{_m(t['total_deducciones'])}"
          f"{_m(t['liquido'])}{_m(t['aporte_patronal'])}")


def planilla_ips_cmd(con, periodo):
    p = nomina.planilla_ips(con, periodo)
    print(f"Planilla IPS {periodo}")
    print(f"{'CI':<12}{'Empleado':<32}{'Base imponible':>16}{'Obrero 9%':>15}{'Patronal 16,5%':>16}")
    print("-" * 91)
    for e in p["empleados"]:
        print(f"{(e['ci'] or '-'):<12}{e['nombre'][:31]:<32}{_m(e['base_imponible'])}"
              f"{_m(e['aporte_obrero'])}{_m(e['aporte_patronal'])}")
    print("-" * 91)
    print(f"{'':<44}{_m(p['total_base'])}{_m(p['total_obrero'])}{_m(p['total_patronal'])}")
    print(f"\nTotal a ingresar al IPS: {_m(p['total_a_ingresar'])}")


def parametros_cmd(con):
    for r in con.execute("SELECT clave, valor, nota FROM parametro ORDER BY clave"):
        print(f"{r['clave']:<28}{r['valor']:<24}{r['nota'] or ''}")


def ruc_cmd(con, numero):
    if "-" in numero:
        print(f"{numero}  ->  {'VÁLIDO' if ruc_mod.es_valido(numero) else 'DÍGITO VERIFICADOR INCORRECTO'}")
    else:
        print(f"{numero}  ->  RUC completo: {ruc_mod.con_dv(numero)}")


def facturas_e_cmd(con, estado=None):
    filas = fe.listar(con, estado)
    print(f"{'ID':>4}  {'Tipo':<5}{'Número':<16}{'Fecha':<12}{'Estado':<12}{'Total':>16}  CDC")
    print("-" * 110)
    for d in filas:
        print(f"{d['id']:>4}  {d['tipo_de']:<5}"
              f"{d['establecimiento']+'-'+d['punto']+'-'+d['numero']:<16}{d['fecha_emision']:<12}"
              f"{d['estado']:<12}{_m(d['total'])}  {d['cdc']}")


def kude_cmd(con, de_id):
    k = fe.kude(con, int(de_id))
    print(f"{k['tipo']}   {k['numero']}   (timbrado {k['timbrado']})")
    print(f"CDC: {k['cdc']}")
    print(f"Emisor:   {k['emisor']['razon_social']}  RUC {k['emisor']['ruc']}")
    print(f"Receptor: {k['receptor']['nombre'] or '-'}  RUC {k['receptor']['ruc'] or '-'}")
    print(f"Fecha: {k['fecha_emision']}   Total: {_m(k['total'])}   Estado: {k['estado']}  ({k['ambiente']})")
    print(f"Consulta: {k['consulta_publica']}")


def integraciones_cmd(con):
    for i in integ.listar_integraciones(con):
        print(f"{i['id']:>4}  {i['slug']:<20}{i['tipo']:<12}{i['nombre']:<28}"
              f"{'activa' if i['activa'] else 'inactiva'}")


def eventos_integracion_cmd(con, slug=None, estado=None):
    for e in integ.listar_eventos(con, slug, estado):
        r = (e['resultado'] or '')[:60]
        print(f"{e['id']:>5}  {e['slug']:<16}{e['external_id']:<18}{e['tipo_evento']:<10}"
              f"{e['estado']:<10}{r}")


def procesar_integraciones_cmd(con, slug=None):
    res = integ.procesar_pendientes(con, slug)
    print(f"Procesados: {len(res['procesados'])}   Errores: {len(res['errores'])}")
    for p in res["procesados"]:
        print(f"  OK  evento {p['evento']} ({p['external_id']})")
    for e in res["errores"]:
        print(f"  ERR evento {e['evento']} ({e['external_id']}): {e['error']}")


def usuarios_cmd(con):
    for u in seguridad.listar_usuarios(con):
        print(f"{u['id']:>4}  {u['usuario']:<16}{u['nombre'][:26]:<28}{u['rol']:<10}"
              f"{'activo' if u['activo'] else 'inactivo':<10}último acceso: {u['ultimo_acceso'] or '-'}")


def crear_usuario_cmd(con, usuario, nombre, rol, clave):
    uid = seguridad.crear_usuario(con, usuario, nombre, clave, rol)
    print(f"Usuario {usuario} creado (id {uid}, rol {rol.upper()}).")


def roles_cmd(con):
    for rol, perms in seguridad.ROLES.items():
        print(f"{rol:<10}{', '.join(sorted(perms))}")


def auditoria_cmd(con, entidad=None, limite="40"):
    for a in seguridad.consultar_auditoria(con, entidad=entidad, limite=int(limite)):
        print(f"{a['ts']:<21}{a['usuario']:<14}{a['accion']:<14}{a['entidad']:<18}"
              f"{str(a['entidad_id'] or ''):<8}{a['detalle'] or ''}")


def verificar_auditoria_cmd(con):
    r = seguridad.verificar_auditoria(con)
    if r["integra"]:
        print(f"Cadena de auditoría ÍNTEGRA ({r['total_verificadas']} registros verificados).")
    else:
        print(f"¡ALERTA! Cadena alterada en el registro {r['fila_alterada']} "
              f"(de {r['total_verificadas']} verificados).")


def backups_cmd(con):
    filas = backups.listar_backups()
    if not filas:
        print("No hay copias de seguridad.")
        return
    for b in filas:
        print(f"{b['modificado']:<21}{b['bytes']:>12,} B   {b['archivo']}")


def backup_cmd(con, etiqueta=None):
    r = backups.crear_backup(etiqueta=etiqueta)
    print(f"Copia creada: {r['archivo']}  ({r['bytes']:,} B, "
          f"{'comprimida' if r['comprimido'] else 'sin comprimir'})")


def cierre_cmd(con, anio):
    s = cierre_mod.estado_cierre(con, int(anio))
    print(f"Ejercicio {s['anio']}")
    print(f"  Ingresos      {_m(s['total_ingresos'])}")
    print(f"  Gastos        {_m(s['total_gastos'])}")
    print(f"  Resultado     {_m(s['resultado'])}")
    print(f"  Regularizado  {'sí' if s['regularizado'] else 'no'}")
    print(f"  Traspasado    {'sí' if s['traspasado'] else 'no'}")
    print(f"  Cerrado       {'sí' if s['cerrado'] else 'no'}")


def regularizar_cmd(con, anio):
    aid = cierre_mod.regularizar(con, int(anio))
    print(f"Ejercicio {anio} regularizado (asiento {aid}).")


def cerrar_ejercicio_cmd(con, anio):
    r = cierre_mod.cerrar_ejercicio(con, int(anio))
    print(f"Ejercicio {anio} cerrado. Resultado {_m(r['resultado'])} "
          f"traspasado a resultados acumulados (asiento {r['asiento_traspaso']}).")


def _libro_iva_print(titulo, r):
    print(f"{titulo}  ({r['desde']} a {r['hasta']})")
    print(f"{'Fecha':<12}{'Comprobante':<24}{'Gravado':>16}{'IVA':>14}{'Total':>16}")
    print("-" * 82)
    for f in r["filas"]:
        print(f"{f['fecha']:<12}{f['comprobante'][:23]:<24}{_m(f['gravado'])}{_m(f['iva'])}{_m(f['total'])}")
    print("-" * 82)
    print(f"{'TOTAL':<36}{_m(r['total_gravado'])}{_m(r['total_iva'])}{_m(r['total'])}")


def libro_iva_ventas_cmd(con, desde=None, hasta=None):
    _libro_iva_print("LIBRO IVA VENTAS", lf.libro_iva_ventas(con, desde, hasta))


def libro_iva_compras_cmd(con, desde=None, hasta=None):
    _libro_iva_print("LIBRO IVA COMPRAS", lf.libro_iva_compras(con, desde, hasta))


def declaracion_iva_cmd(con, periodo, saldo_favor=None):
    # sin saldo_favor explícito en la línea de comandos, se deja en None para
    # que formulario_120 arrastre solo el saldo del período anterior (igual que
    # la API/web) — pasar "0" a mano sigue forzando saldo_favor_anterior=0.0
    sf = None if saldo_favor is None else float(saldo_favor)
    d = mg_mod.declaracion_mensual(con, periodo, sf)
    f = d["formulario_120"]
    print(f"DECLARACIÓN IVA — {d['empresa']['razon_social']} (RUC {d['empresa']['ruc']})")
    print(f"Período {periodo}  ·  {d['comprobantes']['ventas']} ventas · {d['comprobantes']['compras']} compras")
    print("-" * 60)
    print(f"  Ventas gravadas 10%   {_m(f['ventas_gravadas_10'])}   débito {_m(f['debito_10'])}")
    print(f"  Ventas gravadas 5%    {_m(f['ventas_gravadas_5'])}   débito {_m(f['debito_5'])}")
    print(f"  Ventas exentas        {_m(f['ventas_exentas'])}")
    print(f"  Ventas exportación    {_m(f['ventas_exportacion'])}")
    print(f"  TOTAL DÉBITO FISCAL   {_m(f['total_debito_fiscal'])}")
    print(f"  Compras gravadas 10%  {_m(f['compras_gravadas_10'])}   crédito {_m(f['credito_10'])}")
    print(f"  Compras gravadas 5%   {_m(f['compras_gravadas_5'])}   crédito {_m(f['credito_5'])}")
    print(f"  TOTAL CRÉDITO FISCAL (bruto)      {_m(f['total_credito_fiscal'])}")
    if f.get("prorrateo"):
        print(f"  Crédito fiscal deducible (prorrateo {f['prorrateo']['factor']*100:.2f}%)  "
              f"{_m(f['credito_fiscal_deducible'])}")
    print(f"  Saldo a favor previo  {_m(f['saldo_favor_anterior'])} "
          f"({f['saldo_favor_anterior_origen']})")
    print("-" * 60)
    print(f"  RESULTADO: {f['resultado']}   {_m(f['iva_a_pagar'] or f['saldo_a_favor'])}")
    print("\n  Exportá el Excel para Marangatú: reportes ... (API /export/declaracion-iva.xlsx)")


def resumen_iva_cmd(con, desde=None, hasta=None):
    r = lf.resumen_iva(con, desde, hasta)
    print(f"Resumen IVA (formulario 120)  {r['desde']} a {r['hasta']}")
    print(f"  Ventas gravadas   {_m(r['ventas_gravadas'])}    Débito fiscal   {_m(r['debito_fiscal'])}")
    print(f"  Compras gravadas  {_m(r['compras_gravadas'])}    Crédito fiscal  {_m(r['credito_fiscal'])}")
    print(f"  -> IVA {r['resultado']}: {_m(r['saldo'])}")


def flujo_caja_cmd(con, desde=None, hasta=None):
    f = lf.flujo_caja(con, desde, hasta)
    print(f"Flujo de caja  {f['desde']} a {f['hasta']}")
    print(f"  Saldo inicial {_m(f['saldo_inicial'])}")
    for k, v in f["entradas"].items():
        print(f"    + {k:<40}{_m(v)}")
    for k, v in f["salidas"].items():
        print(f"    - {k:<40}{_m(-v)}")
    print(f"  Flujo neto    {_m(f['flujo_neto'])}")
    print(f"  Saldo final   {_m(f['saldo_final'])}   ({'cuadra' if f['cuadra'] else 'DESCUADRE'})")


def libro_diario_cmd(con, desde=None, hasta=None):
    d = lf.libro_diario(con, desde, hasta)
    for a in d["asientos"]:
        marca = " (ANULADO)" if a["anulado"] else ""
        print(f"\n#{a['id']}  {a['fecha']}  {a['concepto']}{marca}")
        for m in a["movimientos"]:
            print(f"    {m['cuenta']:<8}{m['nombre'][:34]:<36}{_m(m['debe'])}{_m(m['haber'])}")
    print(f"\nTOTales  debe {_m(d['total_debe'])}   haber {_m(d['total_haber'])}")


def vacaciones_cmd(con, empleado_id, desde, hasta, pago):
    vid = liq_mod.registrar_vacaciones(con, int(empleado_id), desde, hasta, pago)
    v = con.execute("SELECT * FROM vacaciones WHERE id=?", (vid,)).fetchone()
    print(f"Vacaciones registradas: {v['dias']:g} días, importe {_m(v['importe'])}, "
          f"líquido {_m(v['liquido'])} (asiento {v['asiento_id']}).")


def liquidacion_cmd(con, empleado_id, fecha_egreso, motivo):
    lid = liq_mod.calcular_liquidacion(con, int(empleado_id), fecha_egreso, motivo,
                                       preaviso_otorgado=False)
    r = liq_mod.recibo_liquidacion(con, lid)
    e, l = r["empleado"], r["liquidacion"]
    print(f"LIQUIDACIÓN FINAL  ·  {e['nombre']}  ·  egreso {fecha_egreso}  ·  {motivo.upper()}")
    print(f"Antigüedad: {l['antiguedad_meses']:.1f} meses")
    print("-" * 64)
    for nombre, c in r["conceptos"].items():
        print(f"  {nombre[:44]:<46}{_m(c['importe'])}")
    print("-" * 64)
    print(f"  {'TOTAL HABERES':<46}{_m(l['total_haberes'])}")
    print(f"  {'(-) Aporte IPS obrero':<46}{_m(l['aporte_obrero'])}")
    print(f"  {'NETO A PAGAR':<46}{_m(l['total_neto'])}")
    print(f"\nID liquidación {lid} — contabilizar con: reportes ... (API /liquidaciones/{lid}/contabilizar)")


def centros_cmd(con):
    for c in centros_mod.listar(con):
        print(f"{c['codigo']:<14}{c['nombre']}")


def crear_centro_cmd(con, codigo, *nombre):
    centros_mod.crear(con, codigo, " ".join(nombre))
    print(f"Centro de costo {codigo} creado.")


def resultado_centros_cmd(con, desde=None, hasta=None):
    r = centros_mod.resultado_por_centro(con, desde, hasta)
    print(f"Resultado por centro de costo  ({r['desde']} a {r['hasta']})")
    print(f"{'Centro':<16}{'Nombre':<28}{'Ingresos':>16}{'Gastos':>16}{'Resultado':>16}")
    print("-" * 92)
    for c in r["centros"]:
        print(f"{c['centro']:<16}{c['nombre'][:27]:<28}{_m(c['ingresos'])}{_m(c['gastos'])}{_m(c['resultado'])}")
    print("-" * 92)
    t = r["total"]
    print(f"{'TOTAL':<44}{_m(t['ingresos'])}{_m(t['gastos'])}{_m(t['resultado'])}")


def activos_cmd(con, a_fecha=None):
    lib = activos_mod.libro_activos(con, a_fecha)
    print(f"Libro de activos fijos  (a {lib['fecha']})")
    print(f"{'ID':>4}  {'Nombre':<26}{'Alta':<12}{'Estado':<7}{'Origen':>16}{'Dep. acum.':>16}{'Neto':>16}")
    print("-" * 113)
    for a in lib["activos"]:
        print(f"{a['id']:>4}  {a['nombre'][:25]:<26}{a['fecha_alta']:<12}{a['estado']:<7}"
              f"{_m(a['valor_origen'])}{_m(a['depreciacion_acumulada'])}{_m(a['valor_neto'])}")
    print("-" * 113)
    print(f"{'TOTAL (en alta)':<48}{_m(lib['total_origen'])}{_m(lib['total_depreciacion'])}{_m(lib['total_neto'])}")


def alta_activo_cmd(con, nombre, fecha, valor, vida_meses, cuenta="2170", contrapartida=None):
    aid = activos_mod.alta_activo(con, nombre, fecha, float(valor), int(vida_meses),
                                  cuenta_activo=cuenta, contrapartida=contrapartida,
                                  generar_asiento=bool(contrapartida))
    print(f"Activo fijo {aid} dado de alta: {nombre} · {_m(float(valor))} · {vida_meses} meses.")


def depreciar_cmd(con, anio, mes, fecha=None):
    r = activos_mod.depreciar_periodo(con, int(anio), int(mes), fecha)
    print(f"Depreciación {r['periodo']}: {len(r['bienes'])} bienes, total {_m(r['total'])} "
          f"(asiento {r['asiento_id']}).")


def baja_activo_cmd(con, activo_id, fecha, valor_venta="0"):
    r = activos_mod.baja_activo(con, int(activo_id), fecha, valor_venta=float(valor_venta))
    print(f"Baja del activo {activo_id}: valor neto {_m(r['valor_neto'])}, "
          f"resultado {_m(r['resultado'])} (asiento {r['asiento_id']}).")


def irp_anual_cmd(con, empleado_id, anio, gastos="0"):
    r = liq_mod.liquidacion_irp_anual(con, int(empleado_id), int(anio),
                                      gastos_deducibles=float(gastos))
    print(f"Liquidación IRP {r['anio']} — {r['empleado']}")
    print(f"  Renta bruta gravada     {_m(r['renta_bruta_gravada'])}")
    print(f"  (-) Aportes IPS          {_m(r['aportes_ips_deducibles'])}")
    print(f"  (-) Gastos deducibles    {_m(r['gastos_deducibles'])}")
    print(f"  = Renta neta             {_m(r['renta_neta'])}")
    print(f"  Impuesto liquidado       {_m(r['impuesto_liquidado'])}")
    print(f"  (-) Retenciones          {_m(r['retenciones_practicadas'])}")
    print(f"  => IRP {r['resultado']}: {_m(r['saldo'])}")


def main(argv: list[str]) -> int:
    empresa = None
    if argv[:1] == ["--empresa"] and len(argv) >= 2:
        empresa, argv = argv[1], argv[2:]
    if not argv:
        print(__doc__)
        return 1
    if empresa:
        from contabilidad.db import conectar_empresa
        con = conectar_empresa(empresa)
    else:
        con = conectar()
    global _DECIMALES
    _DECIMALES = config.get_int(con, "moneda_decimales", 2)
    cmd, args = argv[0], argv[1:]
    despacho = {
        "balance-comprobacion": balance_comprobacion,
        "balance-general": balance_general,
        "estado-resultados": estado_resultados,
        "mayor": mayor,
        "plan": plan,
        "terceros": terceros_cmd,
        "estado-cuenta": estado_cuenta,
        "pendientes": pendientes_cmd,
        "vencidos": vencidos_cmd,
        "aging": aging_cmd,
        "bancos": bancos_cmd,
        "conciliacion": conciliacion,
        "sugerencias": sugerencias,
        "existencias": existencias,
        "kardex": kardex,
        "stock-minimo": stock_minimo,
        "empleados": empleados_cmd,
        "recibo": recibo_cmd,
        "libro-sueldos": libro_sueldos_cmd,
        "planilla-ips": planilla_ips_cmd,
        "parametros": parametros_cmd,
        "ruc": ruc_cmd,
        "facturas-e": facturas_e_cmd,
        "kude": kude_cmd,
        "integraciones": integraciones_cmd,
        "eventos-integracion": eventos_integracion_cmd,
        "procesar-integraciones": procesar_integraciones_cmd,
        "usuarios": usuarios_cmd,
        "crear-usuario": crear_usuario_cmd,
        "roles": roles_cmd,
        "auditoria": auditoria_cmd,
        "verificar-auditoria": verificar_auditoria_cmd,
        "backups": backups_cmd,
        "backup": backup_cmd,
        "cierre": cierre_cmd,
        "regularizar": regularizar_cmd,
        "cerrar-ejercicio": cerrar_ejercicio_cmd,
        "libro-iva-ventas": libro_iva_ventas_cmd,
        "libro-iva-compras": libro_iva_compras_cmd,
        "resumen-iva": resumen_iva_cmd,
        "declaracion-iva": declaracion_iva_cmd,
        "flujo-caja": flujo_caja_cmd,
        "libro-diario": libro_diario_cmd,
        "vacaciones": vacaciones_cmd,
        "liquidacion": liquidacion_cmd,
        "irp-anual": irp_anual_cmd,
        "centros": centros_cmd,
        "crear-centro": crear_centro_cmd,
        "resultado-centros": resultado_centros_cmd,
        "activos": activos_cmd,
        "alta-activo": alta_activo_cmd,
        "depreciar": depreciar_cmd,
        "baja-activo": baja_activo_cmd,
    }
    if cmd not in despacho:
        print(__doc__)
        return 1
    despacho[cmd](con, *args)
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
