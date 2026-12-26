"""Feature flags: gradual rollout without redeploying.

Two layers, evaluated env-first then org-overrides:

- **Defaults** declared in code (``DEFAULT_FLAGS``) so a flag that no longer
  exists anywhere is dead, not half-on.
- **Environment overrides** (``CERTUS_FLAG_<NAME>=1/0``) for ops toggling.
- **Per-org overrides** persisted in the ``feature_flags`` table so rollout can
  target pilot customers; served through the API with standard auth.

Flags are booleans only — anything fancier is configuration, not a flag.
Unknown flags read as ``False`` and are reported in ``/features`` as unknown
so stale rows get cleaned up.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

#: name -> (default enabled?, description)
DEFAULT_FLAGS: dict[str, tuple[bool, str]] = {
    "analytics_dashboards": (
        True,
        "Expose the analytics reporting endpoints in the UI",
    ),
    "gaeb_export": (True, "GAEB DA86 priced-offer download"),
    "supplier_self_service": (False, "Suppliers answer via shareable portal"),
    "white_label": (False, "Custom logo/colors per organization"),
    "billing": (
        False,
        "Subscription billing endpoints (Stripe TEST/LIVE behind env seam)",
    ),
    "integrations": (
        False,
        "OAuth connector surface (CRM/email/calendar per-tenant connections)",
    ),
}


def _env_key(name: str) -> str:
    return "CERTUS_FLAG_" + name.upper().replace("-", "_")


def _env_value(name: str) -> bool | None:
    raw = os.environ.get(_env_key(name), "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return None


class FlagService:
    """Reads flags for one org; DB layer optional (tests/dev without Postgres)."""

    def __init__(self, session_factory: Callable[[], Session] | None = None):
        self._sf = session_factory

    def is_enabled(self, name: str, *, org_id: str | None = None) -> bool:
        registered = name in DEFAULT_FLAGS
        env = _env_value(name)
        if env is not None:
            # ops override wins even for unknown names (kill-switch semantics)
            return env

        default = DEFAULT_FLAGS.get(name, (False, ""))[0] if registered else False

        org_override = self._org_override(name, org_id)
        if org_override is not None:
            return org_override
        return default

    def _org_override(self, name: str, org_id: str | None) -> bool | None:
        from db.models import FeatureFlag

        if self._sf is None or org_id is None or not DEFAULT_FLAGS.get(name):
            return None
        try:
            with self._sf() as session:
                row = session.scalar(
                    select(FeatureFlag).where(
                        FeatureFlag.name == name,
                        FeatureFlag.org_id.is_(None)
                        if org_id is None
                        else (FeatureFlag.org_id == _uuid_or_none(org_id)),
                    )
                )
                if row is not None:
                    return bool(row.enabled)
                global_row = session.scalar(
                    select(FeatureFlag).where(
                        FeatureFlag.name == name, FeatureFlag.org_id.is_(None)
                    )
                )
                return bool(global_row.enabled) if global_row else None
        except Exception:  # noqa: BLE001 - flags must never break a request
            return None

    def describe(self) -> dict[str, dict]:
        out = {}
        for name, (default, description) in DEFAULT_FLAGS.items():
            env = _env_value(name)
            out[name] = {
                "default": default,
                "description": description,
                "env_override": env,
                "effective_env_key": _env_key(name),
            }
        return out


def _uuid_or_none(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError):
        return None


__all__ = ["DEFAULT_FLAGS", "FlagService"]
