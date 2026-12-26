"""Persistence DB root (imported by the alembic scaffold).

The root ``alembic/env.py`` does ``from core.persistence.db import Base``.
This module keeps that contract stable while the real models live in the
``db/`` package (``db/base.py``, ``db/models/``).
"""

from __future__ import annotations

from db.base import Base

__all__ = ["Base"]
