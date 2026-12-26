"""WS-5: observability - Prometheus metrics + Sentry error capture.

Both are env-gated and non-breaking:

- Prometheus: ``setup_metrics`` instruments every request with counters and a
  latency histogram and exposes ``GET /metrics`` in Prometheus text format. The
  scrape endpoint sits outside ``/api/v1`` so the auth gate never locks it out.
- Sentry: ``setup_sentry`` only initialises the SDK when ``CERTUS_SENTRY_DSN``
  is set; without it, it is a strict no-op. DSNs are read at app build time.
"""

from __future__ import annotations

import os
import secrets
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

_HTTP_REQUESTS_TOTAL = Counter(
    "certus_http_requests_total",
    "Total HTTP requests handled by the Certus API",
    ["method", "route", "status"],
)
_HTTP_REQUEST_DURATION = Histogram(
    "certus_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route"],
)
_UPLOADS_TOTAL = Counter(
    "certus_uploads_total",
    "Tender .ONLV uploads ingested",
)
_EXPORTS_TOTAL = Counter(
    "certus_exports_total",
    "Priced .ONLV exports released",
)
_EXPORT_BLOCKS_TOTAL = Counter(
    "certus_export_blocks_total",
    "Exports blocked by the compliance gate (KO or unconfirmed)",
)


def setup_metrics(app: FastAPI) -> None:
    """Wire request instrumentation and the ``/metrics`` scrape endpoint."""

    @app.middleware("http")
    async def _instrument(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        duration = time.perf_counter() - start
        route = getattr(request.scope.get("route"), "path", request.url.path)
        _HTTP_REQUESTS_TOTAL.labels(request.method, route, str(response.status_code)).inc()
        _HTTP_REQUEST_DURATION.labels(request.method, route).observe(duration)
        return response

    @app.get("/metrics")
    def metrics(request: Request) -> Response:
        """Prometheus scrape endpoint.

        F24 (security-testing 2026-09-20): gated by ``CERTUS_METRICS_TOKEN``
        (or, as a fallback, the legacy shared ``CERTUS_AUTH_TOKEN``) via
        ``Authorization: Bearer`` or ``X-API-Key``. With neither configured
        the endpoint stays open (dev mode). The gate runs in-process so the
        scrape path remains outside ``/api/v1`` for the standard middleware
        auth gate.
        """
        expected = (
            os.environ.get("CERTUS_METRICS_TOKEN", "").strip()
            or os.environ.get("CERTUS_AUTH_TOKEN", "").strip()
        )
        if expected:
            supplied = request.headers.get("X-API-Key") or ""
            if not supplied:
                authorization = request.headers.get("Authorization")
                if authorization:
                    scheme, _, value = authorization.partition(" ")
                    if scheme.lower() == "bearer":
                        supplied = value.strip()
            if not supplied or not secrets.compare_digest(supplied, expected):
                raise HTTPException(status_code=401, detail="missing or invalid metrics token")
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


def record_upload() -> None:
    _UPLOADS_TOTAL.inc()


def record_export() -> None:
    _EXPORTS_TOTAL.inc()


def record_export_block() -> None:
    _EXPORT_BLOCKS_TOTAL.inc()


def setup_sentry(dsn: str | None = None) -> bool:
    """Initialise Sentry only when a DSN is configured. Returns True if so."""
    dsn = dsn or os.environ.get("CERTUS_SENTRY_DSN", "").strip()
    if not dsn:
        return False
    import sentry_sdk

    sentry_sdk.init(
        dsn=dsn,
        traces_sample_rate=_traces_sample_rate(),
        profiles_sample_rate=0.0,
        environment=os.environ.get("CERTUS_ENV", "production"),
        release=os.environ.get("CERTUS_RELEASE", "certus@v0.0.1"),
        send_default_pii=False,
    )
    return True


def _traces_sample_rate() -> float:
    """Tracing sample rate: ``CERTUS_SENTRY_TRACES_RATE`` (default 0.1).

    The legacy ``CERTUS_SENTRY_TRACES_SAMPLE_RATE`` name is still honored as
    a fallback so existing deployments do not silently change behaviour.
    Invalid values fall back to the documented default rather than crashing
    the boot path.
    """
    raw = os.environ.get("CERTUS_SENTRY_TRACES_RATE", "").strip()
    if not raw:
        raw = os.environ.get("CERTUS_SENTRY_TRACES_SAMPLE_RATE", "").strip()
    try:
        return float(raw) if raw else 0.1
    except ValueError:
        return 0.1
