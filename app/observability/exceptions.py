"""Typed exception handling.

Three handlers are installed (in ``install_exception_handlers``):

- ``HTTPException`` -> ``{error, detail, request_id}`` with the exception's
  status code.
- ``RequestValidationError`` -> ``422`` with a compact field/msg list.
- anything else -> ``500`` ``{error: "internal_error", request_id}``. The
  **full traceback is logged server-side only** and never appears in the
  body. The response is deliberately terse: a client gets the request id to
  quote when reporting the failure, never the stack.

Every body carries the active correlation id so logs and client reports
line up.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .logging import current_correlation_id, get_logger

logger = get_logger("certus.http")


def _body(
    error: str,
    detail: Any,
    status: int,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    return {
        "error": error,
        "detail": detail,
        "request_id": correlation_id or current_correlation_id(),
    }


async def _http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=_body(
            error=_status_name(exc.status_code),
            detail=exc.detail,
            status=exc.status_code,
        ),
    )


async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {
            "loc": ".".join(str(p) for p in e.get("loc", [])),
            "msg": e.get("msg", "invalid"),
            "type": e.get("type", "value_error"),
        }
        for e in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=_body(error="validation_error", detail=errors, status=422),
    )


async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    # Server-side only: full traceback, tied to the correlation id. Uses
    # logger.error(..., exc_info=True) — NOT logger.exception() — because
    # Logger.exception() accepts no keyword fields, and we want the extra
    # context fields in the JSON log line.
    logger.error(
        "unhandled error",
        exc_info=exc,
        error_type=type(exc).__name__,
        method=request.method,
        path=request.url.path,
    )
    # This handler runs at ServerErrorMiddleware level, OUTSIDE the
    # request-context middleware, so the contextvar has already been reset
    # as the exception unwound. The correlation id set on request.state
    # survives — use it for BOTH the body and the header so the client can
    # quote one id when reporting the failure.
    correlation_id = getattr(request.state, "correlation_id", None) or current_correlation_id()
    return JSONResponse(
        status_code=500,
        content=_body(
            error="internal_error",
            detail="an internal error occurred; report request_id to support",
            status=500,
            correlation_id=correlation_id,
        ),
        headers={"X-Request-ID": correlation_id},
    )


def _status_name(status: int) -> str:
    return {
        400: "bad_request",
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        409: "conflict",
        422: "unprocessable_entity",
        429: "too_many_requests",
        500: "internal_error",
        501: "not_implemented",
        503: "service_unavailable",
    }.get(status, "http_error")


def install_exception_handlers(app: FastAPI) -> None:
    """Register the typed handlers on ``app``."""
    app.add_exception_handler(HTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(Exception, _unhandled_handler)


__all__ = ["install_exception_handlers"]
