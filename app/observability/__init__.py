"""WS-P5: logging & observability.

Public surface (wired into ``app/api/main.py`` by the lead during
integration; parallel workstreams never edit ``main.py`` themselves):

- ``configure_observability(app)`` — JSON logging, correlation-id middleware,
  typed exception handlers, Sentry (guarded).
- ``include_routers(app)`` — /health, /ready, /metrics.
- ``get_logger(name)`` — structured JSON logger bound to the current
  correlation-id contextvar.
- ``record_pipeline_stage(stage, duration_seconds)`` — feeds the
  per-pipeline-stage histogram exposed on /metrics.
"""

from .exceptions import install_exception_handlers
from .logging import ContextualLogger, get_logger, setup_logging
from .metrics import (
    MetricsRegistry,
    record_http_request,
    record_pipeline_stage,
    registry,
)
from .middleware import RequestContextMiddleware
from .routers import health_router, metrics_router, ready_router
from .sentry import init_sentry
from .wiring import configure_observability, include_routers

__all__ = [
    "ContextualLogger",
    "MetricsRegistry",
    "RequestContextMiddleware",
    "configure_observability",
    "get_logger",
    "health_router",
    "include_routers",
    "init_sentry",
    "install_exception_handlers",
    "metrics_router",
    "ready_router",
    "record_http_request",
    "record_pipeline_stage",
    "registry",
    "setup_logging",
]
