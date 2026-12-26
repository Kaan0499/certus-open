"""JSON structured logging with a correlation-id contextvar.

Every log line emitted through :func:`get_logger` is a single JSON object on
its own line, so a log pipeline (Loki/CloudWatch/Datadog) can index it
without a parser. Fields always present: ``ts``, ``level``, ``logger``,
``message``, ``correlation_id`` (from the request context, ``"-"`` outside a
request). Extra keyword arguments become additional JSON fields, e.g.::

    logger.info("reply ingested", quote_id=q.quote_id, status=q.status.value)
"""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

#: Correlation id of the in-flight request. The middleware sets it; anything
#: logging inside a request handler picks it up automatically.
correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "certus_correlation_id", default="-"
)


def current_correlation_id() -> str:
    """Return the active correlation id, or ``"-"`` outside a request."""
    return correlation_id_var.get()


class JsonFormatter(logging.Formatter):
    """Emit one JSON object per log line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", None) or current_correlation_id(),
        }
        for key, value in getattr(record, "extra_fields", {}).items():
            payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class ContextualLogger(logging.Logger):
    """Logger that forwards ``extra`` kwargs into the JSON formatter."""

    def _log(  # type: ignore[override]
        self,
        level: int,
        msg: object,
        args: tuple[Any, ...] = (),
        exc_info: Any = None,
        extra: Mapping[str, Any] | None = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        **kwargs: Any,
    ) -> None:
        merged = dict(extra or {})
        merged["extra_fields"] = kwargs
        super()._log(level, msg, args, exc_info, merged, stack_info, stacklevel)


def get_logger(name: str) -> ContextualLogger:
    """Return a contextual logger bound to the correlation-id contextvar."""
    logger = logging.getLogger(name)
    if not isinstance(logger, ContextualLogger):
        # First access under this name: subclass it in place so callers get
        # the keyword-extra behavior regardless of creation order.
        logger.__class__ = ContextualLogger
    return logger  # type: ignore[return-value]


def setup_logging(level: str = "INFO") -> None:
    """Install the JSON handler on the root logger (idempotent)."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_certus_json", False):
            return  # already configured
    handler = logging.StreamHandler(sys.stdout)
    handler._certus_json = True  # type: ignore[attr-defined]
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level)
    # Keep uvicorn's access log readable, not JSON-mangled: it already prints
    # its own line format; route it through the same handler without breaking.
    logging.getLogger("uvicorn.error").propagate = True


__all__ = [
    "ContextualLogger",
    "JsonFormatter",
    "correlation_id_var",
    "current_correlation_id",
    "get_logger",
    "setup_logging",
]
