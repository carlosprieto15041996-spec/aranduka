"""Bandeja de facturas leídas en lote: se suben hasta 50, se leen en segundo
plano y se revisan una por una antes de registrarlas."""
import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import config, lote_facturas as lf
from tests.test_sifen_guia import _cdc, _xml_recibido


def _jpg():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (800, 400), "white").save(b, "JPEG")
    return b.getvalue()


# ---------------------------------------------------------------- módulo
def test_estados_y_reencolado_de_interrumpidos(con):
    a = lf.crear(con, "a.jpg", "x-a.jpg")
    b = lf.crear(con, "b.jpg", "x-b.jpg")
    assert lf.tomar(con, a)["estado"] == "LEYENDO"
    assert lf.tomar(con, a) is None                     # nadie lo lee dos veces
    # a quedó LEYENDO hace mucho (el servidor se reinició) y b PENDIENTE sin hilo
    con.execute("UPDATE borrador_factura SET leyendo_desde = '2000-01-01T00:00:00' WHERE id = ?", (a,))
    con.commit()
    assert sorted(lf.interrumpidos(con, set())) == [a, b]
    assert lf.interrumpidos(con, {a, b}) == []          # los que ya están en la cola no se repiten
    with pytest.raises(lf.ErrorLote, match="Todavía no se leyó"):
        lf.obtener(con, b)


def test_bandeja_llena(con, monkeypatch):
    monkeypatch.setattr(lf, "MAX_EN_BANDEJA", 2)
    lf.crear(con, "a.jpg", None)
    lf.crear(con, "b.jpg", None)
    with pytest.raises(lf.ErrorLote, match="bandeja"):
        lf.crear(con, "c.jpg", None)


# ---------------------------------------------------------------- por la API
@pytest.fixture
def api(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import empresas, ocr, seguridad
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    slug = empresas.crear(control, "Empresa Ejemplo")["slug"]
    control.commit()
    lecturas = []

    def extraer(ruta, *a, **k):
        lecturas.append(ruta)
        if len(lecturas) == 2:
            raise RuntimeError("la IA no respondió")
        c = ocr.parsear_texto("")
        c.update(numero=f"001-001-000000{len(lecturas)}", fecha="2026-12-01", total=110_000)
        return {"campos": c, "motor": "test"}
    monkeypatch.setattr(ocr, "extraer", extraer)
    from fastapi.testclient import TestClient
    from api import main
    # sin hilos: la lectura corre en el momento
    monkeypatch.setattr(main, "_lote_encolar", lambda s, bid: main._lote_procesar(s, bid))
    with TestClient(main.app) as cli:
        tok = cli.post("/auth/login", json={"usuario": "admin",
                                            "clave": "clave-larga-123"}).json()["token"]
        cli.hdr = {"Authorization": f"Bearer {tok}", "X-Empresa": slug}
        cli.lecturas = lecturas
        yield cli


def _subir(api, nombre, datos, tipo="image/jpeg"):
    r = api.post("/facturas-lote", headers=api.hdr, files={"archivo": (nombre, datos, tipo)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_subir_revisar_y_registrar_una_por_una(api):
    a = _subir(api, "uno.jpg", _jpg())
    b = _subir(api, "dos.jpg", _jpg())            # la lectura falla
    filas = {x["id"]: x for x in api.get("/facturas-lote", headers=api.hdr).json()}
    assert filas[a]["estado"] == "LISTO" and filas[a]["numero"] == "001-001-0000001"
    assert filas[a]["total"] == 110_000
    assert filas[b]["estado"] == "ERROR" and "no respondió" in filas[b]["error"]
    # nada se registró todavía
    assert api.get("/facturas", headers=api.hdr).json() == [] or \
        all(f.get("numero") != "001-001-0000001" for f in api.get("/facturas", headers=api.hdr).json())

    # reintentar la que falló
    assert api.post(f"/facturas-lote/{b}/reintentar", headers=api.hdr).status_code == 200
    assert api.get(f"/facturas-lote/{b}", headers=api.hdr).json()["campos"]["numero"] == "001-001-0000003"

    # revisar y registrar la primera
    r = api.get(f"/facturas-lote/{a}", headers=api.hdr).json()
    assert r["borrador_id"] == a and r["imagen"]
    t = api.post("/terceros", headers=api.hdr,
                 json={"tipo": "PROVEEDOR", "nombre": "Proveedor SA", "nif": "80098765-9"}).json()
    f = api.post("/facturas", headers=api.hdr, json={
        "tipo": "COMPRA", "tercero_id": t["id"], "numero": r["campos"]["numero"],
        "fecha": "2026-12-01", "items": [{"descripcion": "Insumos", "precio_unitario": 110_000,
                                           "cantidad": 1, "iva_tasa": 0.10}],
        "origen": "OCR", "imagen": r["imagen"], "borrador_id": a})
    assert f.status_code in (200, 201), f.text
    ids = [x["id"] for x in api.get("/facturas-lote", headers=api.hdr).json()]
    assert a not in ids and b in ids                # la registrada sale de la bandeja
    assert api.delete(f"/facturas-lote/{a}", headers=api.hdr).status_code == 400

    # descartar la otra: se va con su foto
    img_b = api.get(f"/facturas-lote/{b}", headers=api.hdr).json()["imagen"]
    assert api.delete(f"/facturas-lote/{b}", headers=api.hdr).status_code == 200
    assert api.get("/facturas-lote", headers=api.hdr).json() == []
    assert api.get(f"/facturas-imagen/{img_b}", headers=api.hdr).status_code == 404
    # la foto de la registrada sigue ahí
    assert api.get(f"/facturas-imagen/{r['imagen']}", headers=api.hdr).status_code == 200


def test_xml_se_lee_al_instante_y_sin_ia(api):
    assert api.put("/parametros/fe_ruc", headers=api.hdr, params={"valor": "80012345"}).status_code == 200
    assert api.put("/parametros/fe_dv", headers=api.hdr, params={"valor": "0"}).status_code == 200
    x = _subir(api, "f.xml", _xml_recibido(_cdc()).encode(), "text/xml")
    otro = _subir(api, "otro.xml", _xml_recibido(_cdc("0001451"), ruc_rec="80055555",
                                                  dv_rec="4").encode(), "text/xml")
    filas = {f["id"]: f for f in api.get("/facturas-lote", headers=api.hdr).json()}
    assert filas[x]["estado"] == "LISTO" and filas[x]["motor"] == "XML SIFEN"
    assert filas[otro]["estado"] == "ERROR" and "otro RUC" in filas[otro]["error"]
    assert api.lecturas == []                        # el XML no pasó por la IA
    r = api.get(f"/facturas-lote/{x}", headers=api.hdr).json()
    assert r["campos"]["cdc"] == _cdc()
    # un XML que falló no se "reintenta": se descarta
    assert api.post(f"/facturas-lote/{otro}/reintentar", headers=api.hdr).status_code == 400


def test_rechaza_lo_que_no_es_factura(api):
    r = api.post("/facturas-lote", headers=api.hdr,
                 files={"archivo": ("x.html", b"<script>alert(1)</script>", "text/html")})
    assert r.status_code == 400
    assert api.get("/facturas-lote", headers=api.hdr).json() == []


def test_borrar_o_editar_una_factura_de_la_bandeja(con):
    """Antes: borrar una compra registrada desde la bandeja daba error 500 (la
    lectura la seguía apuntando por clave foránea)."""
    from contabilidad import facturas, lote_facturas, terceros
    from contabilidad.facturas import Item
    prov = terceros.crear(con, "PROVEEDOR", "Prov Bandeja SA")
    bid = lote_facturas.crear(con, "f.jpg", None, estado="LISTO", resultado={"campos": {}})
    fid = facturas.registrar(con, "COMPRA", prov, "001-001-0000901", "2026-12-01",
                             [Item("Algo", 110_000, 1, 0.10)], cuenta="6000")
    lote_facturas.marcar_registrada(con, bid, fid)
    con.commit()
    # editar: la lectura queda vinculada a la factura nueva
    nuevo = facturas.editar(con, fid, tercero_id=prov, numero="001-001-0000901",
                            fecha="2026-12-01", items=[Item("Algo", 220_000, 1, 0.10)])
    b = con.execute("SELECT estado, factura_id FROM borrador_factura WHERE id = ?", (bid,)).fetchone()
    assert b["estado"] == "REGISTRADA" and b["factura_id"] == nuevo
    # borrar: anda y la lectura vuelve a la bandeja para revisarla de nuevo
    facturas.eliminar(con, nuevo)
    b = con.execute("SELECT estado, factura_id FROM borrador_factura WHERE id = ?", (bid,)).fetchone()
    assert b["estado"] == "LISTO" and b["factura_id"] is None
