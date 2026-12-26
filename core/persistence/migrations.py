"""Programmatic Alembic migration runner.

Lets the app / tests / deploy pipeline run ``alembic upgrade head`` through
Python rather than a manual CLI call. ``alembic.ini`` at the repo root drives
the actual migration; this helper points at it and overrides the database URL.
"""

from __future__ import annotations

from pathlib import Path

import alembic.command
import alembic.config

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ALEMBIC_INI = _REPO_ROOT / "alembic.ini"


def run_migrations(url: str) -> None:
    """Apply all migrations against ``url``."""
    cfg = alembic.config.Config(str(_ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", url)
    alembic.command.upgrade(cfg, "head")


__all__ = ["run_migrations"]
