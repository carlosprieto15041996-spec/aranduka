"""Bandeja de revisión: leer muchas facturas y registrarlas de a una."""
import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import borradores


def _lectura(n=1, total=110_000):
    return {"imagen": f"f-{n}.jpg", "tipo": "COMPRA", "motor": "Gemini", "aviso": None,
            "ruc_tercero": "80012345-0",
            "campos": {"numero": f"001-001-000000{n}", "fecha": "2026-12-01", "total": total,
                       "confianza": 0.95, "items": []}}


def test_guardar_listar_descartar_y_registrar(con):
    a = borradores.guardar(con, "a.jpg", _lectura(1))
    b = borradores.guardar(con, "b.jpg", {**_lectura(2), "aviso": "No se pudo leer"})
    pend = borradores.listar(con)
    assert [p["id"] for p in pend] == [a, b]
    assert pend[0]["revisar"] is False and pend[1]["revisar"] is True     # con aviso: mirar
    assert "lectura" not in pend[0]                                      # la lista es liviana
    full = borradores.obtener(con, a)
    assert full["lectura"]["campos"]["numero"] == "001-001-0000001"
    assert full["lectura"]["borrador_id"] == a
    borradores.descartar(con, b)
    with pytest.raises(borradores.ErrorBorrador):
        borradores.descartar(con, b)                                     # ya descartada
    borradores.marcar_registrada(con, a, factura_id=None)
    assert borradores.listar(con) == []
    assert borradores.resumen(con) == {"PENDIENTE": 0, "REGISTRADA": 1, "DESCARTADA": 1}


@pytest.fixture
def api(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "0")
    from contabilidad import empresas, ocr
    slug = empresas.crear(control, "Empresa Bandeja")["slug"]
    control.commit()
    monkeypatch.setattr(ocr, "extraer", lambda ruta, *a, **k: {
        "campos": {**ocr.parsear_texto(""), "numero": "001-001-0000077", "total": 220_000,
                   "confianza": 0.9, "ruc_emisor": "80098765-9", "fecha": "2026-12-01"},
        "motor": "test"})
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        cli.h = {"X-Empresa": slug}
        yield cli


def _jpg():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (900, 600), "white").save(b, "JPEG")
    return b.getvalue()


def test_lote_a_bandeja_y_registro_desde_el_borrador(api):
    for i in range(3):
        r = api.post("/facturas/ocr?bandeja=1", headers=api.h,
                     files={"archivo": (f"f{i}.jpg", _jpg(), "image/jpeg")})
        assert r.status_code == 200, r.text
        assert r.json()["borrador_id"]
    # sin bandeja=1 no se guarda nada (lectura suelta, como antes)
    api.post("/facturas/ocr", headers=api.h, files={"archivo": ("x.jpg", _jpg(), "image/jpeg")})
    d = api.get("/borradores-factura", headers=api.h).json()
    assert len(d["borradores"]) == 3 and d["resumen"]["PENDIENTE"] == 3
    bid = d["borradores"][0]["id"]
    lect = api.get(f"/borradores-factura/{bid}", headers=api.h).json()["lectura"]
    assert lect["campos"]["numero"] == "001-001-0000077" and lect["borrador_id"] == bid
    # el contador verifica y registra: sale de la bandeja
    t = api.post("/terceros", headers=api.h, json={"tipo": "PROVEEDOR", "nombre": "Prov SA",
                                                   "nif": "80098765-9"}).json()
    f = api.post("/facturas", headers=api.h, json={
        "tipo": "COMPRA", "tercero_id": t["id"], "numero": "001-001-0000077",
        "fecha": "2026-12-01", "items": [{"descripcion": "Algo", "precio_unitario": 220_000,
                                          "cantidad": 1, "iva_tasa": 0.1}],
        "cuenta": "6000", "origen": "OCR", "borrador_id": bid})
    assert f.status_code == 201, f.text
    d = api.get("/borradores-factura", headers=api.h).json()
    assert len(d["borradores"]) == 2 and d["resumen"]["REGISTRADA"] == 1
    # descartar otro
    otro = d["borradores"][0]["id"]
    assert api.post(f"/borradores-factura/{otro}/descartar", headers=api.h).status_code == 200
    assert len(api.get("/borradores-factura", headers=api.h).json()["borradores"]) == 1
