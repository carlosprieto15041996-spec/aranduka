"""Fotos de facturas en malas condiciones (borrosas, oscuras, con sombra) y la
cuenta sugerida a partir del historial de la empresa."""
import io
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import facturas, ocr, terceros
from contabilidad.facturas import Item

Image = pytest.importorskip("PIL.Image")
from PIL import ImageDraw, ImageFilter, ImageFont, ImageOps, ImageStat  # noqa: E402


def _factura(w=1600, h=2000):
    im = Image.new("RGB", (w, h), (245, 242, 235))
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.load_default(size=30)
    except TypeError:                     # Pillow < 10.1: fuente fija chica
        f = ImageFont.load_default()
    y = 80
    for i in range(30):
        d.text((90, y), f"{i + 1:2d} Tornillo autoperforante 8x{i + 10}mm  x{i + 2}  {12_500 * (i + 1)}",
               fill=(20, 20, 20), font=f)
        y += 55
    return im


def _ruido(im, sigma=8):
    from PIL import ImageChops
    n = Image.effect_noise(im.size, sigma).convert("RGB")
    return ImageChops.add(im, n, scale=1, offset=-128)


def test_calidad_detecta_foto_movida_y_oscura():
    nitida = _ruido(_factura())
    assert ocr.calidad_imagen(nitida) == []
    movida = _ruido(_factura().filter(ImageFilter.GaussianBlur(3)))
    assert any("movida" in a for a in ocr.calidad_imagen(movida))
    oscura = _ruido(_factura().point(lambda v: int(v * 0.3)))
    assert any("oscura" in a for a in ocr.calidad_imagen(oscura))
    chica = _factura().resize((600, 750))
    assert any("baja resolución" in a for a in ocr.calidad_imagen(chica))


def test_mejorar_saca_la_sombra():
    im = _factura()
    # sombra: la mitad derecha mucho más oscura
    sombra = Image.new("L", im.size, 255)
    ImageDraw.Draw(sombra).rectangle([im.width // 2, 0, im.width, im.height], fill=110)
    from PIL import ImageChops
    con_sombra = ImageChops.multiply(im, Image.merge("RGB", (sombra,) * 3))
    plano = ocr._mejorar(con_sombra)
    izq = plano.crop((0, 0, 80, im.height))                 # margen sin texto
    der = plano.crop((im.width - 80, 0, im.width, im.height))
    # el papel queda igual de claro de los dos lados
    assert abs(ImageStat.Stat(izq).mean[0] - ImageStat.Stat(der).mean[0]) < 15
    assert ImageStat.Stat(der).mean[0] > 200


def test_foto_de_costado_se_endereza_y_se_achica(tmp_path):
    im = _factura(4000, 3000)                                # 12 MP apaisada
    exif = Image.Exif()
    exif[0x0112] = 6                                         # "rotar 90°" (celular vertical)
    ruta = tmp_path / "foto.jpg"
    im.save(ruta, exif=exif, quality=95)
    datos, media = ocr._bytes_y_media(str(ruta))
    out = Image.open(io.BytesIO(datos))
    assert media == "image/jpeg"
    assert out.size[1] > out.size[0]                         # ya viene derecha (vertical)
    assert max(out.size) <= ocr._LADO_MAX
    assert len(datos) < 5 * 1024 * 1024


def test_reintenta_con_la_foto_mejorada(tmp_path):
    ruta = tmp_path / "f.png"
    _factura().save(ruta)
    leidas = []

    def fake(r, insistir_items=False):
        leidas.append(r)
        if r.endswith("-mejorada.png"):
            return {"total": 110_000, "confianza": 0.9, "monto_dudoso": False, "items": [1]}
        return {"total": 11_000, "confianza": 0.4, "monto_dudoso": True, "items": []}

    c = ocr._con_reintento(fake, str(ruta), t_ini=__import__("time").monotonic())
    assert len(leidas) == 2 and c["total"] == 110_000 and c["foto_mejorada"]
    assert not os.path.exists(leidas[1])                     # el temporal se borra


def test_no_reintenta_si_la_lectura_es_buena(tmp_path):
    ruta = tmp_path / "f.png"
    _factura().save(ruta)
    leidas = []

    def fake(r, insistir_items=False):
        leidas.append(r)
        return {"total": 110_000, "confianza": 0.95}

    ocr._con_reintento(fake, str(ruta), t_ini=__import__("time").monotonic())
    assert len(leidas) == 1


def test_extraer_agrega_avisos_de_calidad(tmp_path, monkeypatch):
    ruta = tmp_path / "movida.png"
    _ruido(_factura().filter(ImageFilter.GaussianBlur(3))).save(ruta)
    monkeypatch.setattr(ocr, "_vision_campos", lambda r, insistir_items=False: {
        "total": 99_000, "confianza": 0.95, "ruc_emisor": "80012345-0", "timbrado": "1",
        "numero": "001-001-0000001", "fecha": "2026-01-01", "revisar": []})
    ocr.configurar_vision("k")
    try:
        c = ocr.extraer(str(ruta))["campos"]
    finally:
        ocr.configurar_vision("")
    assert any("movida" in a for a in c["revisar"]) and c["confianza"] <= 0.8


def test_tesseract_usa_la_version_mejorada_si_lee_mejor(tmp_path):
    ruta = tmp_path / "f.png"
    _factura().save(ruta)
    t = ocr.ExtractorTesseract.__new__(ocr.ExtractorTesseract)
    bueno = ("RUC: 80012345-0 Timbrado: 12345678\nFactura 001-001-0000001\n"
             "Fecha: 05/09/2026\nTotal a pagar: 110.000")
    t._ocr = lambda img: bueno if img.mode == "L" else "ilegible"
    assert t.texto(str(ruta)) == bueno


# ---------------- cuenta sugerida por historial ----------------
def _cargar(con, prov, numero, desc, cuenta):
    return facturas.registrar(con, "COMPRA", prov, numero, "2026-03-10",
                              [Item(desc, 110_000, 1, 0.10)], cuenta=cuenta)


def test_cuenta_por_facturas_parecidas(con):
    # el estudio carga el combustible de los rodados en 6290, no en la 6250 de la regla
    p1 = terceros.crear(con, "PROVEEDOR", "Estación Ruta 2")
    _cargar(con, p1, "001-001-0000001", "Gasoil tipo III", "6290")
    p2 = terceros.crear(con, "PROVEEDOR", "Estación Mburucuyá")
    _cargar(con, p2, "001-001-0000002", "Gasoil premium", "6290")
    nuevo = terceros.crear(con, "PROVEEDOR", "Estación Nueva")
    cod, motivo = facturas.sugerir_cuenta_detalle(con, "COMPRA", nuevo, [{"descripcion": "GASOIL"}])
    assert cod == "6290" and "parecidas" in motivo and "gasoil" in motivo
    # sin historial parecido sigue la regla por palabra clave
    otro = terceros.crear(con, "PROVEEDOR", "Surtidor Mariscal")
    cod, motivo = facturas.sugerir_cuenta_detalle(con, "COMPRA", otro, [{"descripcion": "Nafta"}])
    assert cod == "6250" and "palabra" in motivo


def test_historial_con_poca_evidencia_no_decide(con):
    p1 = terceros.crear(con, "PROVEEDOR", "Comercial Ybytyruzú")
    _cargar(con, p1, "001-001-0000001", "Cable", "6220")
    nuevo = terceros.crear(con, "PROVEEDOR", "Comercial Acaray")
    # una sola factura con una sola palabra en común: no alcanza
    cod, motivo = facturas.sugerir_cuenta_detalle(con, "COMPRA", nuevo, [{"descripcion": "cable"}])
    assert cod == "6000" and "defecto" in motivo


def test_tercero_conocido_gana_y_la_ia_se_valida(con):
    p = terceros.crear(con, "PROVEEDOR", "Prov conocido")
    _cargar(con, p, "001-001-0000001", "algo", "6240")
    assert facturas.sugerir_cuenta_detalle(con, "COMPRA", p)[0] == "6240"
    nuevo = terceros.crear(con, "PROVEEDOR", "Prov nuevo")
    cod, motivo = facturas.sugerir_cuenta_detalle(con, "COMPRA", nuevo, cuenta_ia="6230")
    assert cod == "6230" and "IA" in motivo
    # la IA no puede proponer una cuenta de ingreso para una compra ni una reservada
    assert facturas.sugerir_cuenta_detalle(con, "COMPRA", nuevo, cuenta_ia="7000")[0] == "6000"
    assert facturas.sugerir_cuenta_detalle(con, "COMPRA", nuevo, cuenta_ia="4000")[0] == "6000"


def test_vision_anthropic_recibe_la_foto_derecha_y_liviana(tmp_path, monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    im = _factura(4000, 3000)
    exif = Image.Exif()
    exif[0x0112] = 6
    ruta = tmp_path / "foto.jpg"
    im.save(ruta, exif=exif, quality=98)
    enviado = {}

    class _Msgs:
        def create(self, **kw):
            enviado.update(kw)
            from types import SimpleNamespace
            return SimpleNamespace(content=[SimpleNamespace(
                type="text", text='{"total": "110.000", "confianza": 0.9}')])

    class _Cli:
        def __init__(self, **kw):
            self.messages = _Msgs()

    monkeypatch.setattr(anthropic, "Anthropic", _Cli)
    ocr.configurar_vision("k")
    try:
        ocr._vision_campos(str(ruta))
    finally:
        ocr.configurar_vision("")
    src = enviado["messages"][0]["content"][0]["source"]
    import base64
    out = Image.open(io.BytesIO(base64.b64decode(src["data"])))
    assert out.size[1] > out.size[0] and max(out.size) <= ocr._LADO_MAX
    assert len(src["data"]) < 10 * 1024 * 1024
