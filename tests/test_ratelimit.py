"""Límite de solicitudes por IP (contabilidad/ratelimit.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import ratelimit


def setup_function(_):
    ratelimit.reiniciar()


def test_permite_hasta_el_maximo_y_despues_bloquea():
    for _ in range(5):
        assert ratelimit.permitir("x", "1.2.3.4", 5, 60)
    assert not ratelimit.permitir("x", "1.2.3.4", 5, 60)


def test_ips_distintas_no_se_afectan():
    for _ in range(5):
        assert ratelimit.permitir("x", "1.1.1.1", 5, 60)
    assert not ratelimit.permitir("x", "1.1.1.1", 5, 60)
    assert ratelimit.permitir("x", "2.2.2.2", 5, 60)


def test_buckets_distintos_no_se_afectan():
    for _ in range(5):
        assert ratelimit.permitir("login", "1.2.3.4", 5, 60)
    assert not ratelimit.permitir("login", "1.2.3.4", 5, 60)
    assert ratelimit.permitir("ocr", "1.2.3.4", 5, 60)


def test_la_ventana_libera_lugar_con_el_tiempo(monkeypatch):
    reloj = [1000.0]
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: reloj[0])
    for _ in range(3):
        assert ratelimit.permitir("x", "1.2.3.4", 3, 10)
    assert not ratelimit.permitir("x", "1.2.3.4", 3, 10)
    reloj[0] += 11        # pasó la ventana entera
    assert ratelimit.permitir("x", "1.2.3.4", 3, 10)
