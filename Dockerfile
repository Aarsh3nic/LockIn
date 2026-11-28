FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Non-root user; no secrets baked in (all config comes from environment variables).
RUN useradd --create-home app && chown -R app /srv
USER app
EXPOSE 8000
# Readiness probe for the API container (the slim image has no curl, so use Python).
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/ready', timeout=2)" || exit 1
# Migrate, seed demo data (idempotent), then serve. No --reload / debug in this image;
# uvicorn's access log is off because the app writes structured JSON request logs itself.
CMD ["sh", "-c", "alembic upgrade head && python -m app.data.seed && uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log"]
