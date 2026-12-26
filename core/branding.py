"""White-label theming (WS-6): theme tokens resolved per tenant.

Resolution precedence (same philosophy as core/flags.py):

    per-org DB overrides  >  named config theme  >  built-in Certus default

- Built-in themes: ``certus`` (the product default) and ``demo-baumaster``
  (a complete second theme proving the token surface is fully overridable).
- Extra themes can be added via ``CERTUS_THEMES`` env JSON without code
  changes.
- Token keys are dotted paths ("colors.primary", "logo.url", ...) and are
  applied by the frontend as CSS custom properties
  (--c-brand-primary etc. - see docs/BRANDING.md).
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

__all__ = ["DEFAULT_THEME", "DEMO_THEME", "apply_override", "load_themes", "resolve_branding"]

#: The canonical Certus theme. These are the DEFAULTS the UI ships with.
DEFAULT_THEME: dict[str, Any] = {
    "product_name": "Certus",
    "logo": {"url": "/assets/logo-certus.svg", "alt": "Certus"},
    "favicon": {"url": "/favicon.svg"},
    "colors": {
        "primary": "#1d4ed8",
        "accent": "#f59e0b",
        "surface": "#ffffff",
        "text": "#0f172a",
    },
}

#: Demo second theme - proves every token is overridable end to end.
DEMO_THEME: dict[str, Any] = {
    "product_name": "BauMaster Suite",
    "logo": {"url": "/assets/logo-baumaster.svg", "alt": "BauMaster"},
    "favicon": {"url": "/favicon-baumaster.svg"},
    "colors": {
        "primary": "#b45309",
        "accent": "#0e7490",
        "surface": "#fffbeb",
        "text": "#292524",
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = json.loads(json.dumps(base))  # cheap deep copy of JSON-able data
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_themes() -> dict[str, dict]:
    """Built-in themes + optional CERTUS_THEMES env JSON additions."""
    themes = {"certus": DEFAULT_THEME, "demo-baumaster": DEMO_THEME}
    raw = os.environ.get("CERTUS_THEMES", "").strip()
    if raw:
        try:
            extra = json.loads(raw)
            if isinstance(extra, dict):
                themes.update(extra)
        except json.JSONDecodeError:
            pass
    return themes


def resolve_branding(session: Session | None, org_id: str) -> dict:
    """Effective branding tokens for one org (never raises on DB trouble)."""
    themes = load_themes()
    base_name = "certus"
    row = None
    if session is not None:
        try:
            from db.models import OrgBranding

            ouid = _uuid(org_id)
            if ouid is not None:
                row = session.scalar(select(OrgBranding).where(OrgBranding.org_id == ouid))
        except Exception:  # noqa: BLE001 - branding must never break a request
            row = None
    if row is not None and getattr(row, "theme_name", None):
        base_name = row.theme_name
    theme = themes.get(base_name, DEFAULT_THEME)
    tokens = dict(getattr(row, "tokens", None) or {})
    effective = _deep_merge(theme, tokens)
    effective["theme"] = base_name
    return effective


def apply_override(theme: dict, override: dict) -> dict:
    """Public helper (used by tests + admin tooling): sparse override merge."""
    return _deep_merge(theme, override)


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError):  # pragma: no cover
        return None
