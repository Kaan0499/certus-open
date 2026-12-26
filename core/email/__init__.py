"""Core email package exports."""

from __future__ import annotations

from core.email.service import EmailService
from core.email.transport import (
    DryRunTransport,
    EmailTransport,
    EmailTransportError,
    HttpApiTransport,
    MessageRef,
    SmtpTransport,
    make_transport,
)

__all__ = [
    "DryRunTransport",
    "EmailService",
    "EmailTransport",
    "EmailTransportError",
    "HttpApiTransport",
    "MessageRef",
    "SmtpTransport",
    "make_transport",
]
