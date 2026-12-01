"""Fotos y PDF de facturas, guardados en la base de la empresa.

Antes se guardaban en `data/facturas/` del contenedor: ese disco se borra en
cada deploy, no entra al backup y era el mismo para todas las empresas. Acá
cada archivo vive en la tabla `adjunto` de la base del cliente, así que se
respalda con ella y otra empresa no lo puede pedir.

Solo se aceptan imágenes y PDF, comprobados por contenido (no por extensión):
un `.html` subido como "factura" se servía tal cual y ejecutaba código en el
navegador de quien lo abría.
"""
from __future__ import annotations

import io
import secrets

MAX_BYTES = 15 * 1024 * 1024      # lo que se acepta subir
LADO_MAX = 2400                    # las fotos se guardan a lo sumo así de grandes
CALIDAD_JPEG = 85

# el XML SIFEN se sirve como texto (nunca como XML/HTML que el navegador ejecute)
TIPOS = {".jpg": "image/jpeg", ".png": "image/png", ".pdf": "application/pdf",
         ".xml": "text/plain; charset=utf-8"}


class ErrorAdjunto(Exception):
    pass


def _es_pdf(datos: bytes) -> bool:
    return datos[:1024].lstrip().startswith(b"%PDF-")


def preparar(datos: bytes) -> tuple[bytes, str]:
    """Valida el archivo y lo deja listo para guardar: (bytes, extensión).

    Las fotos se rotan según EXIF, se achican a LADO_MAX y se guardan en JPEG
    (una foto de celular de 4 MB queda en unos 300-600 KB)."""
    if not datos:
        raise ErrorAdjunto("El archivo está vacío.")
    if len(datos) > MAX_BYTES:
        raise ErrorAdjunto(f"El archivo pesa más de {MAX_BYTES // (1024 * 1024)} MB.")
    if _es_pdf(datos):
        return datos, ".pdf"
    from PIL import Image, ImageOps
    try:
        img = Image.open(io.BytesIO(datos))
        img.load()
    except Exception:
        raise ErrorAdjunto("Solo se aceptan fotos (JPG, PNG, WEBP…) o PDF.") from None
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    if max(img.size) > LADO_MAX:
        img.thumbnail((LADO_MAX, LADO_MAX))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=CALIDAD_JPEG, optimize=True)
    return out.getvalue(), ".jpg"


def guardar(con, datos: bytes, ext: str, *, commit: bool = True) -> str:
    """Guarda un archivo ya preparado y devuelve su nombre (aleatorio)."""
    if ext not in TIPOS:
        raise ErrorAdjunto("Tipo de archivo no permitido.")
    nombre = f"f-{secrets.token_urlsafe(18)}{ext}"
    con.execute("INSERT INTO adjunto (nombre, tipo, datos) VALUES (?, ?, ?)",
                (nombre, TIPOS[ext], datos))
    if commit:
        con.commit()
    return nombre


def leer(con, nombre: str) -> tuple[bytes, str] | None:
    """(bytes, tipo MIME) del adjunto, o None si no está en esta empresa."""
    row = con.execute("SELECT tipo, datos FROM adjunto WHERE nombre = ?", (nombre,)).fetchone()
    if not row:
        return None
    return bytes(row["datos"]), row["tipo"]
