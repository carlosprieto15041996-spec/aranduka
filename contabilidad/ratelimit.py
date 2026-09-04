"""Límite de solicitudes por IP para endpoints sensibles (login, OCR): frena
la fuerza bruta distribuida (probar muchos usuarios desde la misma IP, donde
el bloqueo por usuario de `seguridad.login` no alcanza) y el abuso del OCR
(cada llamada gasta cuota/plata de un proveedor externo).

En memoria del proceso — alcanza porque el servicio corre en una sola
instancia de Render sin `--workers` (ver render.yaml/Dockerfile). Si algún
día se escala a más de una instancia o worker, este diccionario deja de ser
compartido entre ellos y hace falta un backend centralizado (Redis) en vez
de esto.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

_lock = threading.Lock()
_golpes: dict[tuple[str, str], deque] = defaultdict(deque)


def permitir(bucket: str, clave: str, maximo: int, ventana_seg: float) -> bool:
    """Ventana deslizante: True si `clave` (típicamente una IP) todavía tiene
    lugar dentro de `maximo` intentos por `ventana_seg` segundos para ese
    `bucket` — y de paso registra este intento. False si ya se pasó (el
    intento rechazado NO se cuenta: no hace falta esperar más de lo justo)."""
    ahora = time.monotonic()
    k = (bucket, clave)
    with _lock:
        dq = _golpes[k]
        piso = ahora - ventana_seg
        while dq and dq[0] < piso:
            dq.popleft()
        if len(dq) >= maximo:
            return False
        dq.append(ahora)
        if len(_golpes) > 50_000:       # límite de memoria ante un ataque con IPs falsificadas
            _purgar(ahora)
        return True


def _purgar(ahora: float) -> None:
    """Ya con el lock tomado: descarta claves sin intentos recientes."""
    vacias = [k for k, dq in _golpes.items() if not dq or dq[-1] < ahora - 3600]
    for k in vacias:
        del _golpes[k]


def reiniciar() -> None:
    """Solo para tests: limpia todos los contadores."""
    with _lock:
        _golpes.clear()
