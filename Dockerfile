# Immagine dell'applicazione: interfaccia web + harness + server MCP (avviato dall'harness come processo figlio).
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Europe/Rome \
    MAGAZZINO_DB=/data/magazzino.db

WORKDIR /app

# le dipendenze prima del codice: la build successiva riusa lo strato se requirements.txt non cambia
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN mkdir -p /data /app/logs /app/risultati

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/stato', timeout=3)"

CMD ["python", "-m", "scripts.avvio_contenitore"]
