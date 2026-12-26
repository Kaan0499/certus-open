# syntax=docker/dockerfile:1
# Certus backend API image.
#
# Installs Python deps from pyproject.toml via editable install so that
# all packages listed in [tool.setuptools] (app, core, domains, spec) are
# importable. The CMD uses the --factory flag because main.py exports
# create_app(), not a bare `app` object.

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Copy project metadata + all source packages listed in pyproject.toml.
# app/ has no __init__.py (namespace package); copy subdirs explicitly.
# db/ is REQUIRED at runtime: the app imports db.models (audit, persistence)
# and the alembic tree lives in db/migrations (alembic.ini script_location).
COPY pyproject.toml ./
COPY app/api ./app/api
COPY app/jobs ./app/jobs
COPY core ./core
COPY domains ./domains
COPY spec ./spec
COPY db ./db
COPY alembic.ini ./alembic.ini

# Install runtime deps (pydantic, fastapi, pyyaml) + uvicorn for serving.
# Editable install makes all [tool.setuptools] packages importable.
RUN pip install --no-cache-dir -e . \
 && pip install --no-cache-dir "uvicorn[standard]>=0.29"

# Non-root runtime user; pre-create bind-mount targets so they exist even
# if the host dirs are not mounted (e.g. during image smoke tests).
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin certus \
 && mkdir -p /app/tasks /app/data \
 && chown -R certus:certus /app

USER certus

EXPOSE 8000

# --factory: main.py exports create_app(), not a module-level `app`.
# --no-proxy-headers (F31, security-testing 2026-09-20): uvicorn's default
# proxy_headers=True rewrites request.client from X-Forwarded-For for peers in
# forwarded_allow_ips (default 127.0.0.1,::1). Behind the nginx/LB that peer IS
# the proxy, so a direct client could spoof XFF and reset the app-side rate
# limiter (F18). XFF trust lives ONLY in the app (CERTUS_TRUST_FORWARDED_FOR +
# CERTUS_TRUSTED_PROXY_IPS) - the server must not silently re-parse it.
CMD ["uvicorn", "app.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
