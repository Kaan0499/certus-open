"""Health/readiness/metrics endpoints.

- ``GET /health`` — liveness; always ``200 {"status":"ok"}`` while the
  process is up.
- ``GET /ready`` — readiness; when ``core.persistence`` is present it runs a
  real ``SELECT 1`` against the configured engine and answers ``503`` on
  failure; before WS-P3 lands it reports ``database: "not_configured"`` with
  ``200`` (the app is genuinely usable without a DB until persistence is
  wired — the in-memory pipeline is the v0 default).
- ``GET /metrics`` — Prometheus text exposition.
"""

from __future__ import annotations

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse, PlainTextResponse

from .metrics import render_metrics

health_router = APIRouter(tags=["ops"])
ready_router = APIRouter(tags=["ops"])
metrics_router = APIRouter(tags=["ops"])


@health_router.get("/health")
def health() -> dict:
    """Liveness probe."""
    return {"status": "ok"}


def _database_ready() -> tuple[bool, str]:
    """Probe the DB if the persistence layer exists; else 'not_configured'."""
    try:
        from core.persistence.db import (
            check_database,  # type: ignore[import-not-found]
        )

        return check_database()  # (bool, detail)
    except (ImportError, ModuleNotFoundError):
        return False, "not_configured"


@ready_router.get("/ready")
def ready() -> Response:
    """Readiness probe: the DB check flips to real once WS-P3 lands."""
    ok, detail = _database_ready()
    status_code = 200 if ok or detail == "not_configured" else 503
    return JSONResponse(
        status_code=status_code,
        content={"status": "ready" if ok else "degraded", "database": detail},
    )


@metrics_router.get("/metrics")
def metrics() -> PlainTextResponse:
    """Prometheus text exposition."""
    return PlainTextResponse(render_metrics(), media_type="text/plain; version=0.0.4")


__all__ = ["health_router", "metrics_router", "ready_router"]
