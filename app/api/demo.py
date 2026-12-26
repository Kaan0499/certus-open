"""Small demo-mode helpers shared across route modules.

Demo mode (``CERTUS_DEMO_MODE=1`` or ``create_app(demo_mode=True)``) is an
app-level, fail-safe-off flag. These helpers let any route read it from the
request without coupling to a particular router.
"""

from __future__ import annotations

from fastapi import Request

__all__ = ["DEMO_GATE_MESSAGE", "is_demo"]

DEMO_GATE_MESSAGE = (
    "Demo-Modus: Diese Aktion ist in der Demo deaktiviert "
    "(keine echten Angebote, keine Abrechnung, keine externen Sends)."
)


def is_demo(request: Request) -> bool:
    """True when the request's app runs in demo mode."""
    return bool(getattr(request.app.state, "demo_mode", False))
