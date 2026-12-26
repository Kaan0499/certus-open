"""Sentry error tracking (guarded).

``init_sentry`` activates Sentry only when ``SENTRY_DSN`` is set — the
default (empty in ``.env.example``) keeps local/dev runs dependency-free and
quiet. The import itself is guarded so the package imports cleanly even if
``sentry-sdk`` is not installed on a worker image.
"""

from __future__ import annotations

import os


def init_sentry(dsn: str | None = None) -> bool:
    """Initialise Sentry if a DSN is available. Returns whether it activated.

    Args:
        dsn: explicit DSN; defaults to the ``SENTRY_DSN`` env var.
    """
    configured = dsn if dsn is not None else os.environ.get("SENTRY_DSN", "")
    if not configured:
        return False
    try:
        import sentry_sdk  # type: ignore[import-not-found]

        sentry_sdk.init(
            dsn=configured,
            traces_sample_rate=0.1,
            environment=os.environ.get("APP_ENV", "development"),
            send_default_pii=False,
        )
        return True
    except (ImportError, ModuleNotFoundError):
        return False


__all__ = ["init_sentry"]
