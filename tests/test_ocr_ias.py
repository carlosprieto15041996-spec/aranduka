"""IAs en equipo: lectura en paralelo, voto por mayoría y reparto del cupo."""
import io
import urllib.error

import pytest

from contabilidad import ocr


@pytest.fixture(autouse=True)
def _limpio():
    ocr._ENFRIADO.clear()
    ocr._TURNO.clear()
    yield
    ocr.configurar_gemini("")
    ocr.configurar_libres(False)
    ocr.configurar_vision("")
    ocr.configurar_consenso("dudosa")
    ocr._ENFRIADO.clear()
    ocr._TURNO.clear()


def _lectura(total=110_000, numero="001-001-0000123", ruc="80012345-0", conf=0.85, **kw):
    c = {"total": total, "numero": numero, "ruc_emisor": ruc, "ruc": ruc,
         "timbrado": "12345678", "fecha": "2026-03-10", "confianza": conf,
         "monto_dudoso": False, "revisar": [],
         "items": [{"descripcion": "x", "cantidad": 1, "precio_unitario": total, "iva_tasa": 0.1}]}
    c.update(kw)
    return c


def _http(code):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b"{}"))


# ---------------------------------------------------------------- combinar
def test_combinar_elige_la_que_coincide_y_vota_los_campos():
    lecturas = [
        ("Gemini", _lectura(total=1_100_000, numero="001-001-0000128", conf=0.95)),  # total mal leído
        ("Groq", _lectura(numero="001-001-0000123")),
        ("Mistral", _lectura(numero="001-001-0000123", conf=0.8)),
    ]
    c, motor = ocr._combinar(lecturas)
    assert c["total"] == 110_000                      # gana el total en que coinciden 2
    assert c["numero"] == "001-001-0000123"
    assert c["ias_coinciden"] == 2 and len(c["ias"]) == 3
    assert c["confianza"] >= 0.9                      # confirmado por dos lectores
    assert motor.startswith("Groq") and "Gemini" in motor
    assert not c["revisar"]


def test_combinar_corrige_un_campo_por_mayoria():
    lecturas = [
        ("Gemini", _lectura(ruc="80012345-9", conf=0.99)),   # base (más confianza)…
        ("Groq", _lectura(ruc="80012345-0")),                # …pero 2 de 3 leen otro RUC
        ("Mistral", _lectura(ruc="80012345-0")),
    ]
    c, _ = ocr._combinar(lecturas)
    assert c["ruc_emisor"] == "80012345-0" and c["ruc"] == "80012345-0"
    assert not any(a.startswith("El RUC") for a in c["revisar"])   # el aviso del DV ya no aplica


def test_combinar_avisa_si_no_coinciden():
    lecturas = [("Gemini", _lectura(total=110_000, numero="001-001-0000001")),
                ("Groq", _lectura(total=250_000, numero="001-001-0000009"))]
    c, _ = ocr._combinar(lecturas)
    assert c["confianza"] <= 0.55
    assert any("totales distintos" in a for a in c["revisar"])
    assert any("número de factura" in a for a in c["revisar"])


def test_combinar_una_sola_lectura_no_la_toca():
    c0 = {"total": 99_000, "confianza": 0.9}
    assert ocr._combinar([("ExtractorVision", c0)]) == (c0, "ExtractorVision")


# ---------------------------------------------------------------- cupo
def test_429_pasa_a_la_otra_clave_y_la_deja_en_espera():
    llamadas = []

    def pedir(modelo, clave):
        llamadas.append((modelo, clave))
        if clave == "k1":
            raise _http(429)
        return _lectura()

    # primera foto: el turno arranca en k1 -> 429 -> k2 con el MISMO modelo
    c = ocr._cascada("P", ["m1", "m2"], ["k1", "k2"], pedir, plazo=50)
    assert c["total"] == 110_000 and llamadas == [("m1", "k1"), ("m1", "k2")]
    # segunda foto: k1+m1 está en espera -> no se la llama
    llamadas.clear()
    ocr._TURNO["P"] = 0
    ocr._cascada("P", ["m1", "m2"], ["k1", "k2"], pedir, plazo=50)
    assert llamadas == [("m1", "k2")]


def test_claves_por_turno_reparten_la_carga():
    vistas = []

    def pedir(modelo, clave):
        vistas.append(clave)
        return _lectura()

    for _ in range(4):
        ocr._cascada("P", ["m1"], ["a", "b"], pedir, plazo=50)
    assert vistas == ["a", "b", "a", "b"]


def test_modelo_inexistente_se_saltea():
    def pedir(modelo, clave):
        if modelo == "viejo":
            raise _http(404)
        return _lectura()

    c = ocr._cascada("P", ["viejo", "nuevo"], ["k"], pedir, plazo=50)
    assert c["modelo_ia"] == "nuevo"
    assert ocr._enfriado(f"P|{ocr._huella('k')}|viejo")


def test_sin_cupo_en_ningun_lado_avisa():
    def pedir(modelo, clave):
        raise _http(429)
    with pytest.raises(ocr.ErrorOCR):
        ocr._cascada("P", ["m1"], ["k"], pedir, plazo=50)
    with pytest.raises(ocr.ErrorOCR, match="sin cupo"):
        ocr._cascada("P", ["m1"], ["k"], pedir, plazo=50)     # todo en espera: ni llama


def test_configuracion_de_claves():
    ocr.configurar_gemini("g1, g2 ,g1")
    assert ocr._GEMINI_KEYS == ["g1", "g2"] and ocr._GEMINI_KEY == "g1"
    ocr.configurar_libres(True, {"ARANDUKA_GROQ_API_KEY": "a,b",
                                 "ARANDUKA_MISTRAL_MODELOS": "x",
                                 "MISTRAL_API_KEY": "m"})
    assert set(ocr._LIBRES) == {"Groq", "Mistral"}
    assert ocr._LIBRES["Groq"]["claves"] == ["a", "b"]
    assert ocr._LIBRES["Mistral"]["modelos"] == ["x"]
    est = ocr.estado_ias()
    assert est["Gemini"]["claves"] == 2 and est["Groq"]["ranuras"] == 2 * len(ocr._LIBRES_CATALOGO["Groq"]["modelos"])
    ocr.configurar_libres(False, {"GROQ_API_KEY": "a"})
    assert not ocr._LIBRES


# ---------------------------------------------------------------- extraer
def test_modo_siempre_consulta_todas_las_gratis_y_no_la_paga(tmp_path, monkeypatch):
    img = tmp_path / "f.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0 no es un jpeg")
    usadas = []

    def gem(ruta, insistir_items=False, plazo=55, **k):
        usadas.append("Gemini")
        return _lectura(conf=0.8)

    def libre(nombre, ruta, insistir_items=False, plazo=40, **k):
        usadas.append(nombre)
        return _lectura(conf=0.8)

    def paga(*a, **k):
        usadas.append("Anthropic")
        return _lectura()

    monkeypatch.setattr(ocr, "_gemini_campos", gem)
    monkeypatch.setattr(ocr, "_libre_campos", libre)
    monkeypatch.setattr(ocr, "_vision_campos", paga)
    ocr.configurar_gemini("g")
    ocr.configurar_libres(True, {"GROQ_API_KEY": "a", "OPENROUTER_API_KEY": "b"})
    ocr.configurar_vision("k")
    ocr.configurar_consenso("siempre")
    r = ocr.extraer(str(img))
    assert sorted(usadas) == ["Gemini", "Groq", "OpenRouter"]
    assert r["campos"]["ias_coinciden"] == 3 and r["campos"]["confianza"] >= 0.95


def test_extraer_usa_la_paga_si_las_gratis_fallan(tmp_path, monkeypatch):
    img = tmp_path / "f.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0 no es un jpeg")

    def falla(*a, **k):
        raise ocr.ErrorOCR("sin cupo")

    monkeypatch.setattr(ocr, "_gemini_campos", falla)
    monkeypatch.setattr(ocr, "_libre_campos", falla)
    monkeypatch.setattr(ocr, "_vision_campos", lambda r, insistir_items=False: _lectura(conf=0.9))
    ocr.configurar_gemini("g")
    ocr.configurar_libres(True, {"GROQ_API_KEY": "a"})
    ocr.configurar_vision("k")
    r = ocr.extraer(str(img))
    assert r["motor"] == "ExtractorVision" and r["campos"]["total"] == 110_000


def test_foto_mejorada_tiene_nombre_unico(tmp_path):
    from PIL import Image
    ruta = tmp_path / "f.png"
    Image.new("RGB", (200, 200), "white").save(ruta)
    a, b = ocr._guardar_mejorada(str(ruta)), ocr._guardar_mejorada(str(ruta))
    assert a != b and a.endswith("-mejorada.png")


# ---------------------------------------------------------------- modo "dudosa" (por defecto)
def _motores_falsos(monkeypatch, lecturas, usadas):
    def gem(ruta, insistir_items=False, plazo=55, **k):
        usadas.append("Gemini")
        v = lecturas["Gemini"]
        if isinstance(v, Exception):
            raise v
        return dict(v)

    def libre(nombre, ruta, insistir_items=False, plazo=40, **k):
        usadas.append(nombre)
        return dict(lecturas[nombre])

    monkeypatch.setattr(ocr, "_gemini_campos", gem)
    monkeypatch.setattr(ocr, "_libre_campos", libre)
    monkeypatch.setattr(ocr, "_guardar_mejorada", lambda r: None)
    ocr.configurar_gemini("g")
    ocr.configurar_libres(True, {"GROQ_API_KEY": "a", "OPENROUTER_API_KEY": "b",
                                 "MISTRAL_API_KEY": "c"})


def _foto(tmp_path):
    img = tmp_path / "f.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0 no es un jpeg")
    return str(img)


def test_lectura_segura_gasta_cupo_de_una_sola_ia(tmp_path, monkeypatch):
    usadas = []
    _motores_falsos(monkeypatch, {"Gemini": _lectura()}, usadas)
    r = ocr.extraer(_foto(tmp_path))
    assert usadas == ["Gemini"] and r["motor"] == "Gemini"


def test_lectura_dudosa_pide_dos_opiniones_y_vota(tmp_path, monkeypatch):
    usadas = []
    _motores_falsos(monkeypatch, {
        "Gemini": _lectura(numero="001-001-0000128", conf=0.5),
        "Groq": _lectura(), "OpenRouter": _lectura(), "Mistral": _lectura(),
    }, usadas)
    r = ocr.extraer(_foto(tmp_path))
    assert sorted(usadas) == ["Gemini", "Groq", "OpenRouter"]        # Mistral no gasta cupo
    assert r["campos"]["numero"] == "001-001-0000123"
    assert r["campos"]["ias_coinciden"] == 3


def test_sin_cupo_en_gemini_lee_la_siguiente(tmp_path, monkeypatch):
    usadas = []
    _motores_falsos(monkeypatch, {"Gemini": ocr.ErrorOCR("Gemini: sin cupo"),
                                  "Groq": _lectura()}, usadas)
    r = ocr.extraer(_foto(tmp_path))
    assert usadas == ["Gemini", "Groq"] and r["motor"] == "Groq"


def test_modo_nunca_no_pide_segunda_opinion(tmp_path, monkeypatch):
    usadas = []
    _motores_falsos(monkeypatch, {"Gemini": _lectura(conf=0.55)}, usadas)
    ocr.configurar_consenso("nunca")
    ocr.extraer(_foto(tmp_path))
    assert usadas == ["Gemini"]


def test_json_con_razonamiento_y_bloque_de_codigo():
    txt = ('<think>el total {quizá} es 110.000</think>\nAcá va:\n```json\n'
           '{"total": "110.000", "numero": "001-001-0000123", "confianza": 0.9}\n```')
    c = ocr._json_de(txt, "Groq")
    assert c["total"] == 110_000 and c["numero"] == "001-001-0000123"
    with pytest.raises(ocr.ErrorOCR):
        ocr._json_de("no hay nada", "Groq")


def test_lee_claves_numeradas_del_entorno():
    env = {"ARANDUKA_GEMINI_API_KEY": "g0", "ARANDUKA_GEMINI_API_KEY1": "g1",
           "ARANDUKA_GEMINI_API_KEY_2": "g2, g0", "ARANDUKA_GEMINI_API_KEYX": "no",
           "ARANDUKA_GROQ_API_KEY1": "q1"}
    assert ocr.claves_del_entorno(("ARANDUKA_GEMINI_API_KEY", "GEMINI_API_KEY"), env) == "g0,g1,g2"
    ocr.configurar_libres(True, env)
    assert ocr._LIBRES["Groq"]["claves"] == ["q1"]

def test_sin_cupo_en_todas_y_sin_tesseract_lo_dice_claro(tmp_path, monkeypatch):
    def falla(*a, **k):
        raise ocr.ErrorOCR("Gemini: sin cupo por ahora (todos sus modelos en espera)")

    monkeypatch.setattr(ocr, "_gemini_campos", falla)
    monkeypatch.setattr(ocr, "_libre_campos", falla)

    def sin_motores(ruta):
        raise ocr.ErrorOCR("No hay motor de lectura disponible.")

    monkeypatch.setattr(ocr, "_motores", sin_motores)
    ocr.configurar_gemini("g")
    ocr.configurar_libres(True, {"GROQ_API_KEY": "a"})
    with pytest.raises(ocr.ErrorOCR) as e:
        ocr.extraer(_foto(tmp_path))
    assert "sin cupo" in str(e.value) and "No hay motor" not in str(e.value)


def test_sin_ia_configurada_sigue_el_aviso_de_motor(tmp_path, monkeypatch):
    def sin_motores(ruta):
        raise ocr.ErrorOCR("No hay motor de lectura disponible.")

    monkeypatch.setattr(ocr, "_motores", sin_motores)
    with pytest.raises(ocr.ErrorOCR, match="No hay motor"):
        ocr.extraer(_foto(tmp_path))


def test_probar_claves_dice_cual_anda_sin_mostrarlas(monkeypatch):
    import json as _json
    import urllib.request

    class _R:
        def __init__(self, obj):
            self.b = _json.dumps(obj).encode()

        def read(self):
            return self.b

    def red(req, timeout=None):
        hdr = {k.lower(): v for k, v in req.header_items()}
        if "groq" in req.full_url:
            raise _http(401)
        if hdr.get("x-goog-api-key") == "g-mala":
            raise _http(400)
        if "mistral" in req.full_url:
            return _R({"data": [{"id": "mistral-small-latest"}]})
        return _R({"models": [{"name": "models/gemini-2.5-flash"}]})

    monkeypatch.setattr(urllib.request, "urlopen", red)
    ocr.configurar_gemini("g-buena,g-mala")
    ocr.configurar_libres(True, {"GROQ_API_KEY": "q", "MISTRAL_API_KEY": "m",
                                 "ARANDUKA_MISTRAL_MODELOS": "mistral-small-latest,pixtral-99"})
    r = ocr.probar_claves()
    assert r["Gemini"]["clave 1"]["estado"] == "ok"
    assert r["Gemini"]["clave 2"]["estado"] == "clave inválida"
    assert r["Groq"]["clave 1"]["estado"] == "clave inválida"
    assert r["Mistral"]["clave 1"]["modelos_que_no_existen"] == ["pixtral-99"]
    assert "g-buena" not in str(r) and "q" not in str(r["Groq"])


def test_ias_libres_mandan_user_agent_propio(tmp_path, monkeypatch):
    # Groq responde 403 al User-Agent por defecto de urllib (Python-urllib).
    import json as _json
    import urllib.request
    foto = tmp_path / "f.jpg"
    foto.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 64)
    ocr.configurar_libres(True, {"ARANDUKA_GROQ_API_KEY": "k"})
    vistos = []

    class _Resp:
        def read(self):
            return _json.dumps({"choices": [{"message": {"content": '{"total": 1}'}}]}).encode()

    def _abrir(req, timeout=None):
        vistos.append(req.get_header("User-agent"))
        return _Resp()

    monkeypatch.setattr(urllib.request, "urlopen", _abrir)
    ocr._libre_campos("Groq", str(foto))
    assert vistos and all(v and not v.startswith("Python-urllib") for v in vistos)


def test_uso_de_ias_se_cuenta_por_dia():
    ocr._USO.clear()

    def pedir(modelo, clave):
        if clave == "k1":
            raise _http(429)
        return _lectura()

    ocr._cascada("P", ["m1"], ["k1", "k2"], pedir, plazo=50)
    hoy = list(ocr.uso_ias().values())[-1]
    assert hoy["P"]["lecturas"] == 1 and hoy["P"]["sin_cupo"] == 1


# ---------------------------------------------------------------- mejoras con datos reales
def test_proveedor_que_no_devuelve_json_se_pausa():
    ocr.configurar_libres(True, {"OPENROUTER_API_KEY": "or"})
    for _ in range(3):
        ocr._sin_json("OpenRouter", "Claro, acá tenés los datos: ...")
    assert ocr._enfriado(f"OpenRouter|{ocr._huella('or')}")


def test_anthropic_sin_credito_se_pausa(monkeypatch, tmp_path):
    ocr._PAGA_PAUSADA_HASTA = 0.0

    def sin_credito(*a, **k):
        raise RuntimeError("Error code: 400 - Your credit balance is too low to access the API")

    monkeypatch.setattr(ocr, "_vision_campos_", sin_credito)
    with pytest.raises(ocr.ErrorOCR, match="sin crédito"):
        ocr._vision_campos(str(tmp_path / "x.jpg"))
    assert ocr.paga_pausada()
    ocr._PAGA_PAUSADA_HASTA = 0.0


def test_tesseract_no_pisa_una_lectura_de_ia_con_total(tmp_path, monkeypatch):
    img = tmp_path / "f.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0 no es un jpeg")
    dudosa = _lectura(conf=0.4)
    dudosa["confianza"] = 0.4
    monkeypatch.setattr(ocr, "_gemini_campos", lambda *a, **k: dict(dudosa))
    llamado = []
    monkeypatch.setattr(ocr, "_motores", lambda r: llamado.append(1) or [])
    ocr.configurar_gemini("g")
    r = ocr.extraer(str(img))
    assert r["motor"] == "Gemini" and r["campos"]["total"] == 110_000
    assert not llamado                                   # ni se corrió Tesseract
    assert any("dudas" in a for a in r["campos"]["revisar"])


# ---------------------------------------------------------------- moneda extranjera y CDC
# (datos inventados con la misma forma que un KuDE real en USD)
def test_factura_en_dolares_se_pasa_a_guaranies():
    """Un KuDE en USD quedaba como guaraníes sin convertir (USD 8.005,14 -> Gs. 8.005)."""
    cdc = "01800123450006017002805522026112911234567890"
    c = ocr._normalizar_vision({
        "ruc_emisor": "80012345-0", "numero": "006-017-0028996", "fecha": "2026-11-29",
        "cdc": cdc, "moneda": "USD", "tipo_cambio": "6388.65",
        "total": "8.005,14", "iva_10": "727,74", "gravado_10": "8.005,14",
        "items": [{"descripcion": "Caja chica", "cantidad": "1560.0",
                   "precio_unitario": "0,4455", "importe": "694,9800", "iva_tasa": 0.1},
                  {"descripcion": "Caja grande", "cantidad": "9360.0",
                   "precio_unitario": "0,7810", "importe": "7.310,1600", "iva_tasa": 0.1}],
        "confianza": 0.9})
    assert c["total"] == 51_142_038 and c["iva_10"] == 4_649_276      # 8.005,14 × 6.388,65
    assert c["moneda"] == "USD" and c["tipo_cambio"] == 6388.65
    assert c["items"][0]["precio_unitario"] == round(0.4455 * 6388.65, 2)
    assert any("USD 8.005,14" in a for a in c["revisar"])
    # se había tomado el número de la remisión: el CDC lo corrige
    assert c["numero"] == "006-017-0028055"
    assert any("según el CDC" in a for a in c["revisar"])


def test_moneda_extranjera_sin_tipo_de_cambio_avisa():
    c = ocr._normalizar_vision({"moneda": "USD", "total": "1.250,50", "confianza": 0.9})
    assert c["total"] == 1250.5
    assert any("sin tipo de cambio" in a for a in c["revisar"])


def test_factura_en_guaranies_no_cambia_y_el_cdc_confirma():
    c = ocr._normalizar_vision({
        "ruc_emisor": "80098765-9", "numero": "001-001-0042302", "fecha": "2026-11-30",
        "cdc": "01800987659001001004230222026113019876543211", "moneda": "Guarani",
        "total": "84.806.400", "iva_10": "7.709.673", "gravado_10": "84.806.400",
        "items": [{"descripcion": "Rollo", "cantidad": "5048", "precio_unitario": "16.800",
                   "importe": "84.806.400", "iva_tasa": 0.1}], "confianza": 0.95})
    assert c["total"] == 84_806_400 and "moneda" not in c
    assert not any("CDC" in a for a in c.get("revisar") or [])
