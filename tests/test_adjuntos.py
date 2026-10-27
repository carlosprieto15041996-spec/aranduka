"""Fotos/PDF de facturas: se guardan en la base de la empresa, no en disco.

Antes iban a data/facturas/ del contenedor (se borraba en cada deploy, no se
respaldaba, era común a todas las empresas y aceptaba cualquier archivo, .html
incluido, que después se servía como página).
"""
import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import adjuntos


def _jpg(lado=3000):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (lado, lado // 2), "white").save(b, "JPEG")
    return b.getvalue()


def test_foto_se_achica_y_queda_en_la_base(con):
    datos, ext = adjuntos.preparar(_jpg(4000))
    assert ext == ".jpg"
    from PIL import Image
    assert max(Image.open(io.BytesIO(datos)).size) == adjuntos.LADO_MAX
    nombre = adjuntos.guardar(con, datos, ext)
    assert nombre.endswith(".jpg") and len(nombre) > 20      # aleatorio, no adivinable
    assert adjuntos.leer(con, nombre) == (datos, "image/jpeg")
    assert adjuntos.leer(con, "f-otro.jpg") is None


def test_pdf_se_guarda_tal_cual(con):
    pdf = b"%PDF-1.4\n%fake\n"
    datos, ext = adjuntos.preparar(pdf)
    assert (datos, ext) == (pdf, ".pdf")
    n = adjuntos.guardar(con, datos, ext)
    assert adjuntos.leer(con, n) == (pdf, "application/pdf")


@pytest.mark.parametrize("contenido", [
    b"<html><script>alert(1)</script></html>",
    b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>",
    b"",
])
def test_rechaza_lo_que_no_es_foto_ni_pdf(contenido):
    with pytest.raises(adjuntos.ErrorAdjunto):
        adjuntos.preparar(contenido)


def test_rechaza_archivo_enorme():
    with pytest.raises(adjuntos.ErrorAdjunto):
        adjuntos.preparar(b"%PDF-" + b"0" * adjuntos.MAX_BYTES)


# ---------------------------------------------------------------- por la API
@pytest.fixture
def api(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import empresas, seguridad, ocr
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    a = empresas.crear(control, "Empresa A")["slug"]
    b = empresas.crear(control, "Empresa B")["slug"]
    control.commit()
    # sin red: el OCR devuelve un borrador vacío
    monkeypatch.setattr(ocr, "extraer", lambda ruta, *a, **k: {
        "campos": ocr.parsear_texto(""), "motor": "test"})
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        tok = cli.post("/auth/login", json={"usuario": "admin",
                                            "clave": "clave-larga-123"}).json()["token"]
        cli.tok = tok
        cli.a, cli.b = a, b
        cli.hdr = lambda slug: {"Authorization": f"Bearer {tok}", "X-Empresa": slug}
        yield cli


def test_subida_queda_en_la_empresa_y_no_en_otra(api):
    r = api.post("/facturas/ocr", headers=api.hdr(api.a),
                 files={"archivo": ("f.jpg", _jpg(800), "image/jpeg")})
    assert r.status_code == 200, r.text
    nombre = r.json()["imagen"]
    # como lo pide el <img src>: token y empresa en la URL
    ok = api.get(f"/facturas-imagen/{nombre}?token={api.tok}&empresa={api.a}")
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/jpeg"
    assert ok.headers["x-content-type-options"] == "nosniff"
    # desde la otra empresa no existe
    assert api.get(f"/facturas-imagen/{nombre}?token={api.tok}&empresa={api.b}").status_code == 404


def test_subida_html_rechazada(api):
    r = api.post("/facturas/ocr", headers=api.hdr(api.a),
                 files={"archivo": ("x.html", b"<script>alert(1)</script>", "text/html")})
    assert r.status_code == 400


def test_archivo_viejo_de_disco_solo_para_la_empresa_que_lo_usa(api, monkeypatch, tmp_path):
    """data/facturas/ (instalaciones viejas) es común a todas las empresas: un
    usuario de A no puede bajar el archivo de B solo porque sabe el nombre."""
    from api import main
    from contabilidad.db import conectar_empresa
    monkeypatch.setattr(main, "FACTURAS_DIR", tmp_path)
    (tmp_path / "vieja-b.jpg").write_bytes(_jpg(200))
    cb = conectar_empresa(api.b)
    tid = cb.execute("INSERT INTO tercero (tipo, nombre) VALUES ('PROVEEDOR', 'X') RETURNING id").fetchone()[0]
    cb.execute("INSERT INTO factura (tipo, tercero_id, numero, fecha, imagen) "
               "VALUES ('COMPRA', ?, '001-001-0000001', '2026-01-01', 'vieja-b.jpg')", (tid,))
    cb.commit()
    cb.close()
    url = "/facturas-imagen/vieja-b.jpg?token={}&empresa={}"
    assert api.get(url.format(api.tok, api.b)).status_code == 200
    assert api.get(url.format(api.tok, api.a)).status_code == 404
