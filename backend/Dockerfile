# InvTrack Industrial API: production image.
# Build:   docker build -t invtrack-api ./backend
# Migrate: docker run --rm --env-file backend/.env.production invtrack-api alembic upgrade head
# Run:     docker run -d --env-file backend/.env.production -p 8000:8000 invtrack-api
# Configuration comes ONLY from environment variables; no .env file is copied into the image.

FROM python:3.12-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN pip install --no-cache-dir uv==0.13.9
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH" \
    APP_ENV=production WEB_CONCURRENCY=2 FORWARDED_ALLOW_IPS=127.0.0.1
RUN useradd --system --no-create-home --home-dir /app invtrack
WORKDIR /app
COPY --from=build --chown=invtrack:invtrack /app /app
# Uploaded product photos. Mount a volume here (docker-compose does) so they survive upgrades.
RUN mkdir -p /app/media && chown invtrack:invtrack /app/media
USER invtrack
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/ready', timeout=4).status != 200)"
# --proxy-headers + FORWARDED_ALLOW_IPS: trust X-Forwarded-For only from the reverse proxy, so
# rate limiting and audit logs see the real client address.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WEB_CONCURRENCY} --proxy-headers --forwarded-allow-ips=${FORWARDED_ALLOW_IPS} --no-server-header --timeout-keep-alive 5"]
