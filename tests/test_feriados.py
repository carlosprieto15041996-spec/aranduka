import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import feriados


def test_domingo_de_pascua():
    # casos conocidos del Computus gregoriano
    assert feriados.domingo_de_pascua(2025) == dt.date(2025, 4, 20)
    assert feriados.domingo_de_pascua(2026) == dt.date(2026, 4, 5)
    assert feriados.domingo_de_pascua(2027) == dt.date(2027, 3, 28)


def test_lista_curada_2026():
    fechas, estimado = feriados.feriados(2026)
    assert estimado is False
    assert "2026-01-01" in fechas
    assert "2026-04-02" in fechas and "2026-04-03" in fechas       # Semana Santa
    assert "2026-03-02" in fechas                                   # Héroes trasladado
    assert "2026-06-22" in fechas                                   # Jura trasladada
    assert "2026-09-28" in fechas                                   # Boquerón adelantado
    assert "2026-03-01" not in fechas                               # la fecha nominal ya no


def test_ano_sin_curar_es_estimado():
    fechas, estimado = feriados.feriados(2030)
    assert estimado is True
    assert "2030-01-01" in fechas and "2030-12-25" in fechas
    # Semana Santa 2030: Pascua 21-abr -> jueves/viernes santo 18 y 19
    assert "2030-04-18" in fechas and "2030-04-19" in fechas


def test_dia_habil_siguiente_salta_fin_de_semana_y_feriado():
    # 2026-09-19 es sábado -> lunes 21
    assert feriados.dia_habil_siguiente(dt.date(2026, 9, 19)) == dt.date(2026, 9, 21)
    # 2026-12-25 (Navidad, viernes) -> lunes 28
    assert feriados.dia_habil_siguiente(dt.date(2026, 12, 25)) == dt.date(2026, 12, 28)
    # un día hábil normal se devuelve igual
    assert feriados.dia_habil_siguiente(dt.date(2026, 9, 21)) == dt.date(2026, 9, 21)


def test_dia_habil_anterior():
    assert feriados.dia_habil_anterior(dt.date(2026, 6, 20)) == dt.date(2026, 6, 19)   # sáb -> vie


def test_excepcion_en_la_base(control):
    # un asueto decretado que no está en la lista
    assert feriados.es_habil(dt.date(2026, 10, 12), control) is True
    feriados.set_excepcion(control, "2026-10-12", "Asueto municipal", fuente="decreto")
    assert feriados.es_habil(dt.date(2026, 10, 12), control) is False
    assert feriados.dia_habil_siguiente(dt.date(2026, 10, 12), control) == dt.date(2026, 10, 13)

    # marcar laborable=1 anula un feriado calculado (p. ej. se corrió por decreto)
    feriados.set_excepcion(control, "2026-12-25", "Navidad (corrida)", laborable=1)
    assert feriados.es_feriado(dt.date(2026, 12, 25), control) is False

    feriados.borrar_excepcion(control, "2026-10-12")
    assert feriados.es_habil(dt.date(2026, 10, 12), control) is True
