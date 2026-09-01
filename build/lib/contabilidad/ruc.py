"""RUC de Paraguay: dígito verificador y validación (módulo 11, base máxima 11)."""
from __future__ import annotations

import re


class ErrorRUC(Exception):
    pass


def digito_verificador(numero: str, base_max: int = 11) -> int:
    """DV de un número (solo dígitos) por módulo 11 con pesos cíclicos 2..base_max."""
    numero = re.sub(r"\D", "", str(numero))
    if not numero:
        raise ErrorRUC("Número vacío")
    total = 0
    peso = 2
    for d in reversed(numero):
        total += int(d) * peso
        peso = 2 if peso >= base_max else peso + 1
    resto = total % 11
    return 0 if resto <= 1 else 11 - resto


def normalizar(ruc: str) -> tuple[str, int]:
    """Devuelve (numero_sin_dv, dv). Acepta 'NNNNNNNN-D' o 'NNNNNNNND' o sin DV."""
    txt = re.sub(r"[^\dkK-]", "", str(ruc)).upper()
    if "-" in txt:
        num, _, dv = txt.partition("-")
        return num, int(dv) if dv.isdigit() else -1
    if len(txt) >= 2:
        return txt[:-1], int(txt[-1]) if txt[-1].isdigit() else -1
    raise ErrorRUC(f"RUC inválido: {ruc}")


def es_valido(ruc: str) -> bool:
    try:
        num, dv = normalizar(ruc)
        return dv >= 0 and digito_verificador(num) == dv
    except (ErrorRUC, ValueError):
        return False


def con_dv(numero: str) -> str:
    """Formatea un número base añadiendo su DV: '80012345' -> '80012345-6'."""
    num = re.sub(r"\D", "", str(numero))
    return f"{num}-{digito_verificador(num)}"


def exigir_valido(ruc: str) -> tuple[str, int]:
    num, dv = normalizar(ruc)
    if dv < 0 or digito_verificador(num) != dv:
        raise ErrorRUC(f"RUC con dígito verificador incorrecto: {ruc}")
    return num, dv
