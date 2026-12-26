"""One-call wiring for the observability stack.

The lead calls these from ``app/api/main.py`` during integration (parallel
workstreams never edit ``main.py`` themselves — file-contention rule):

- ``configure_observability(app)`` — JSON logging, request-context middleware
  (correlation ids), typed exception handlers, Sentry (guarded).
- ``include_routers(app)`` — /health, /ready, /metrics.
"""

from __future__ import annotations

from fastapi import FastAPI

from .exceptions import install_exception_handlers
from .logging import setup_logging
from .middleware import RequestContextMiddleware
from .routers import health_router, metrics_router, ready_router
from .sentry import init_sentry


def configure_observability(app: FastAPI) -> None:
    """Install logging, correlation middleware, and typed error handlers."""
    setup_logging()
    app.add_middleware(RequestContextMiddleware)
    install_exception_handlers(app)
    init_sentry()


def include_routers(app: FastAPI) -> None:
    """Mount the ops routers (/health, /ready, /metrics)."""
    app.include_router(health_router)
    app.include_router(ready_router)
    app.include_router(metrics_router)


__all__ = ["configure_observability", "include_routers"]
