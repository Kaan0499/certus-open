"""Request-context middleware.

Responsibilities, in order:

1. Resolve the correlation id: honor an incoming ``X-Request-ID`` (so a
   client can trace its own call end-to-end) or mint a fresh UUID.
2. Store it on ``request.state.correlation_id`` AND in the
   ``correlation_id_var`` contextvar, so any log line emitted anywhere in
   the handler stack (including a simulated multi-stage chain) carries it.
3. Echo it back on ``X-Request-ID`` in the response.
4. Feed the request counter + duration histogram (see ``metrics.py``).

The metric recording runs in a ``finally`` block so even a request whose
handler raises is counted; the header echo on the exception path is handled
by the typed unhandled-exception handler (``exceptions.py``), which sources
the correlation id from ``request.state``.

Also exposes a convenience context manager, ``with_correlation_id``, that
the tests (and any background job) use to simulate a request context without
an actual HTTP call — this is how a multi-stage pipeline keeps one id.
"""

from __future__ import annotations

import contextlib
import re
import time
import uuid
from collections.abc import Callable, Iterator

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from .logging import correlation_id_var
from .metrics import record_http_request


def new_request_id() -> str:
    """Mint a fresh correlation id."""
    return str(uuid.uuid4())


#: Collapse dynamic path segments (uuids, pipe_N, hex ids) into a stable
#: route template so the metrics ``path`` label stays bounded.
_PATH_TEMPLATE = re.compile(
    r"(?:pipe|tender)_[A-Za-z0-9]+|"
    r"(?<=/)[0-9a-f]{8,64}(?=/)|"
    r"(?<=/)[0-9]+(?=/)|"
    r"(?<=/)job_[A-Za-z0-9]+"
)


def route_template(path: str) -> str:
    """Map a concrete request path to a bounded route template for metrics."""
    return _PATH_TEMPLATE.sub("{id}", path)


@contextlib.contextmanager
def with_correlation_id(correlation_id: str) -> Iterator[str]:
    """Run a block with ``correlation_id`` active in the contextvar.

    Used by background workers and by tests that simulate a multi-stage
    request chain without hitting HTTP.
    """
    token = correlation_id_var.set(correlation_id)
    try:
        yield correlation_id
    finally:
        correlation_id_var.reset(token)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Attach a correlation id to every request and record metrics."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        correlation_id = request.headers.get("X-Request-ID") or new_request_id()
        request.state.correlation_id = correlation_id
        started = time.monotonic()
        response: Response | None = None
        with with_correlation_id(correlation_id):
            try:
                response = await call_next(request)
            finally:
                status = response.status_code if response is not None else 500
                duration = time.monotonic() - started
                record_http_request(
                    method=request.method,
                    path=route_template(request.url.path),
                    status=status,
                    duration_seconds=duration,
                )
        assert response is not None  # unreachable on the exception path
        response.headers["X-Request-ID"] = correlation_id
        return response


__all__ = ["RequestContextMiddleware", "new_request_id", "route_template", "with_correlation_id"]
