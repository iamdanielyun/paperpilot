# One image, four process types. Web, worker, beat and the market-data
# stream all run the same code; fly.toml decides which command each gets.
FROM python:3.13-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=config.settings.prod

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libpq-dev curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/pyproject.toml ./
RUN pip install --upgrade pip && pip install -e . && pip install psycopg[binary] gunicorn

COPY backend/ ./

# Static files for the admin and the DRF browsable API. The SPA is not served
# from here — it lives on GitHub Pages.
RUN python manage.py collectstatic --noinput --settings=config.settings.dev || true

RUN useradd --create-home --uid 10001 app && chown -R app:app /app
USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8000/healthz || exit 1

# Daphne, not gunicorn: the app serves WebSockets as well as HTTP, so the
# whole thing speaks ASGI.
CMD ["daphne", "-b", "0.0.0.0", "-p", "8000", "config.asgi:application"]
