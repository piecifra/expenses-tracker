# syntax=docker/dockerfile:1

# One Dockerfile for linux/amd64 and linux/arm64. CI builds both platforms with
# buildx, assembles one OCI image index and smoke-tests each architecture; see
# scripts/ci/multiarch-smoke.sh and the docker-multiarch job.

# ---- 1. build the web front end
# BuildKit builds this stage once on the build host ($BUILDPLATFORM) and copies
# the architecture-independent output into each target image. That keeps the
# linux/arm64 build from running npm and Vite under QEMU.
FROM --platform=$BUILDPLATFORM node:22-alpine AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# vite.config.js writes the build to ../backend/static
RUN npm run build

# ---- 2. Python app serving the API and the built front end
FROM python:3.12-slim-bookworm AS runtime

# Reported by /api/health, /api/ready and the OCI labels below.
ARG APP_VERSION=dev

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data \
    STATIC_DIR=/app/static \
    APP_VERSION=${APP_VERSION} \
    TZ=Europe/Zurich

LABEL org.opencontainers.image.title="Expenses" \
      org.opencontainers.image.description="Self-hosted expense tracker (FastAPI + Svelte)" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.licenses="MIT"

# pg_dump/pg_restore are used for PostgreSQL pre-migration backups. Debian
# bookworm only ships client 15, which refuses to dump a PostgreSQL 16 server,
# so install the matching client from the PostgreSQL apt repository.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
 && install -d /usr/share/postgresql-common/pgdg \
 && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc \
      -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
 && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" \
      > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client-16 \
 && apt-get purge -y --auto-remove gnupg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY --from=frontend /src/backend/static ./static
COPY VERSION ./VERSION

# The image runs as an unprivileged user by default. Sources must be readable
# regardless of the build host's file modes; /data is chowned so a fresh named
# volume inherits the ownership. Compose may override the UID/GID with
# PUID/PGID when a NAS bind mount must stay owned by the DSM user.
RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app \
 && chmod -R a+rX ./app ./static \
 && mkdir -p /data/backups /data/exports /data/reports \
 && chown -R app:app /data \
 && chmod 0750 /data

VOLUME ["/data"]
EXPOSE 8000
USER app

# Readiness (not liveness): fails while the database is unreachable or still
# migrating. --start-period covers the first-run migration of a large SQLite DB.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/ready', timeout=4).status == 200 else 1)"

STOPSIGNAL SIGTERM
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
