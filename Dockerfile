FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app/bootstrap/core \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

RUN pip install --no-cache-dir "cryptography==42.0.8" "openai>=1.0,<3" \
    && useradd --create-home --uid 10001 app

COPY --chown=app:app src/ /app/src/
COPY --chown=app:app bootstrap/core/ /app/bootstrap/core/
COPY --chown=app:app bootstrap/competition_server/ /app/bootstrap/competition_server/

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read()"]

CMD ["python", "-m", "bootstrap.competition_server"]
