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
# Migrate, seed demo data (idempotent), then serve. No --reload / debug in this image.
CMD ["sh", "-c", "alembic upgrade head && python -m app.data.seed && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
