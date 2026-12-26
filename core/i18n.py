"""Backend i18n (WS-5): ONE catalogue per locale, shared with the UI.

The locale JSON files under ``app/web/src/i18n/locales/`` are the single
source of truth. The backend uses the ``backend.*`` and ``email.*``
namespaces; de-AT is canonical and always falls back when a key or locale
is missing.

Usage::

    from core.i18n import translate, render_email_template

    translate("backend.billing.disabled", locale="en")
    render_email_template("rfq", "fr", reference="LV-42",
                          project="Bauhof", due_date="01.10.2026",
                          sender="office@certus.example.com")
"""

from __future__ import annotations

import json
import os
from functools import cache
from typing import Any

__all__ = [
    "CANONICAL_LOCALE",
    "SUPPORTED_LOCALES",
    "available_locales",
    "catalog",
    "render_email_template",
    "translate",
]

CANONICAL_LOCALE = "de"
SUPPORTED_LOCALES = ("de", "en", "fr", "it")

#: repo-root relative location of the shared catalogues
LOCALE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "app",
    "web",
    "src",
    "i18n",
    "locales",
)


@cache
def _load(locale: str) -> dict[str, Any]:
    path = os.path.join(LOCALE_DIR, f"{locale}.json")
    with open(path, encoding="utf-8") as fh:
        loaded: dict[str, Any] = json.load(fh)
        return loaded


def catalog(locale: str) -> dict[str, Any]:
    """The full flat catalogue for one locale (empty dict if unknown)."""
    if locale not in SUPPORTED_LOCALES:
        return {}
    return dict(_load(locale))


def available_locales() -> list[str]:
    return [
        loc for loc in SUPPORTED_LOCALES if os.path.exists(os.path.join(LOCALE_DIR, f"{loc}.json"))
    ]


def translate(key: str, *, locale: str = CANONICAL_LOCALE, **params: Any) -> str:
    """Look up a string; falls back to canonical de, then to the key."""
    for candidate in (locale, CANONICAL_LOCALE):
        table = _load(candidate) if candidate in SUPPORTED_LOCALES else {}
        value: Any | None = table.get(key)
        if value is not None:
            rendered: str = value.format(**params) if params else value
            return rendered
    return key


def render_email_template(template: str, locale: str, **params: Any) -> dict[str, str]:
    """Render an email (subject + body parts) in one locale.

    Template ``rfq`` -> keys ``email.rfq.subject/greeting/intro/closing/
    signature``; ``reminder`` -> subject/body; ``invite`` -> subject/body
    (team invites, phase B2).
    """

    def tl(suffix: str) -> str:
        return translate(f"email.{template}.{suffix}", locale=locale, **params)

    if template == "rfq":
        return {
            "subject": tl("subject"),
            "greeting": tl("greeting"),
            "intro": tl("intro"),
            "closing": tl("closing"),
            "signature": tl("signature"),
        }
    if template in {"reminder", "invite"}:
        return {"subject": tl("subject"), "body": tl("body")}
    raise KeyError(f"unknown_email_template:{template}")
