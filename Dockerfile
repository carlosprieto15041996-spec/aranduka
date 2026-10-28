FROM python:3.12-slim

WORKDIR /app

# tesseract (OCR de fotos) + poppler (rasterizar PDFs escaneados) + español
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-spa poppler-utils \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md VERSION ./
COPY contabilidad/ ./contabilidad/
COPY api/ ./api/
COPY scripts/ ./scripts/
COPY web/ ./web/

# reintentos y timeout más largos: PyPI a veces corta la descarga a mitad
RUN pip install --no-cache-dir --retries 5 --timeout 120 ".[postgres]"

# Identificador de compilación (la interfaz avisa de la actualización cuando cambia).
# Muchos hosts lo pasan solos:  --build-arg ARANDUKA_BUILD=$SOURCE_COMMIT
ARG ARANDUKA_BUILD=""
ENV ARANDUKA_BUILD=$ARANDUKA_BUILD

# SQLite por defecto (volumen); PostgreSQL si se define DATABASE_URL.
ENV CONTABILIDAD_DB=/data/contabilidad.db
# Login obligatorio: un servidor nunca arranca abierto (la primera visita pide
# crear el administrador). Para una prueba local sin login: -e ARANDUKA_SEGURIDAD_ACTIVA=0
ENV ARANDUKA_SEGURIDAD_ACTIVA=1
ENV PORT=8000
VOLUME ["/data"]
EXPOSE 8000

# Crea/actualiza el esquema y el plan de cuentas (idempotente) y arranca la API.
# Usa $PORT (Render/Railway lo definen); por defecto 8000.
CMD ["sh", "-c", "python -m scripts.init_db && uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
