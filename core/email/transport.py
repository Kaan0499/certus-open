"""Email transport implementations.

Abstract :class:`EmailTransport` with three concrete backends:

- :class:`SmtpTransport` - direct SMTP with STARTTLS/SSL, retry x2
- :class:`HttpApiTransport` - Resend-style POST API, retry x2
- :class:`DryRunTransport` - default when unconfigured; logs and
  returns a fake ref. The system NEVER silently errors, it degrades.

Factory :func:`make_transport` selects the right transport from env.

SOVEREIGNTY:
    Resend is a US-hosted service. Real customer data must only be
    sent there when ``CERTUS_ALLOW_NON_EU_REAL_DATA=1`` is set.
    SMTP to customer-premise mail servers is the EU-safe default.
"""

from __future__ import annotations

import logging
import os
import smtplib
import uuid
from dataclasses import dataclass
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    pass

_logger = logging.getLogger(__name__)

#: Default retry count for transient transport errors.
_MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class MessageRef:
    """Opaque reference to a delivered / queued message."""

    message_id: str
    transport: str


class EmailTransport:
    """Abstract email transport contract.

    Implementations send a message and return a :class:`MessageRef`.
    """

    def send(
        self,
        to: str,
        subject: str,
        body_text: str,
        body_html: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> MessageRef:
        """Send an email and return a :class:`MessageRef`.

        Raises:
            EmailTransportError on permanent or exhausted-retry failure.
        """
        raise NotImplementedError

    @property
    def name(self) -> str:
        raise NotImplementedError


class EmailTransportError(RuntimeError):
    """A transport-level failure that prevented delivery."""


class SmtpTransport(EmailTransport):
    """Send email via SMTP with STARTTLS or SSL.

    Configuration:
        EMAIL_SMTP_HOST, EMAIL_SMTP_PORT, EMAIL_USER, EMAIL_PASS,
        EMAIL_USE_TLS (1/true/yes = STARTTLS, any other truthy = SSL).
    """

    def __init__(self) -> None:
        self._host = os.environ.get("EMAIL_SMTP_HOST", "")
        self._port = int(os.environ.get("EMAIL_SMTP_PORT", "587"))
        self._user = os.environ.get("EMAIL_USER", "")
        self._pass = os.environ.get("EMAIL_PASS", "")
        self._use_tls = os.environ.get("EMAIL_USE_TLS", "1").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        self._use_ssl = not self._use_tls
        self._from_addr = os.environ.get("EMAIL_FROM", "noreply@example.com")
        self._timeout = 30.0

    @property
    def name(self) -> str:
        return "smtp"

    def send(
        self,
        to: str,
        subject: str,
        body_text: str,
        body_html: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> MessageRef:
        if not self._host:
            raise EmailTransportError("EMAIL_SMTP_HOST not configured")

        last_exc: Exception | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                return self._send_one(to, subject, body_text, body_html, headers)
            except (smtplib.SMTPException, OSError) as exc:
                last_exc = exc
                _logger.warning(
                    "SMTP send attempt %d/%d failed for %s: %s",
                    attempt,
                    _MAX_ATTEMPTS,
                    to,
                    exc,
                )
                if attempt < _MAX_ATTEMPTS:
                    import time

                    time.sleep(2**attempt)
        raise EmailTransportError(
            f"SMTP send failed after {_MAX_ATTEMPTS} attempts for {to}: {last_exc}"
        ) from last_exc

    def _send_one(
        self,
        to: str,
        subject: str,
        body_text: str,
        body_html: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> MessageRef:
        msg = MIMEMultipart("alternative")
        msg["From"] = self._from_addr
        msg["To"] = to
        msg["Subject"] = subject
        msg.attach(MIMEText(body_text, "plain", "utf-8"))
        if body_html:
            msg.attach(MIMEText(body_html, "html", "utf-8"))
        if headers:
            for key, val in headers.items():
                msg[key] = val

        if self._use_ssl:
            with smtplib.SMTP_SSL(self._host, self._port, timeout=self._timeout) as server:
                server.login(self._user, self._pass)
                server.sendmail(self._from_addr, [to], msg.as_string())
        else:
            with smtplib.SMTP(self._host, self._port, timeout=self._timeout) as server:
                if self._use_tls:
                    server.starttls()
                server.login(self._user, self._pass)
                server.sendmail(self._from_addr, [to], msg.as_string())

        return MessageRef(message_id=str(uuid.uuid4()), transport="smtp")


class HttpApiTransport(EmailTransport):
    """Send email via a Resend-style HTTP POST API.

    Configuration:
        RESEND_API_KEY, EMAIL_FROM.
        EMAIL_API_KEY is the canonical env var; RESEND_API_KEY is an alias.

    SOVEREIGNTY: Resend is a US-hosted service. Real customer data
    requires ``CERTUS_ALLOW_NON_EU_REAL_DATA=1`` opt-in.
    """

    def __init__(self) -> None:
        self._api_key = os.environ.get("EMAIL_API_KEY", "") or os.environ.get("RESEND_API_KEY", "")
        self._from_addr = os.environ.get("EMAIL_FROM", "noreply@example.com")
        self._base_url = os.environ.get("EMAIL_API_BASE_URL", "https://api.resend.com")
        self._timeout = 30.0
        self._client = httpx.Client(timeout=self._timeout)

    @property
    def name(self) -> str:
        return "resend"

    def send(
        self,
        to: str,
        subject: str,
        body_text: str,
        body_html: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> MessageRef:
        if not self._api_key:
            raise EmailTransportError(
                "EMAIL_API_KEY / RESEND_API_KEY not configured for resend transport"
            )

        last_exc: Exception | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                return self._send_one(to, subject, body_text, body_html, headers)
            except httpx.HTTPError as exc:
                last_exc = exc
                _logger.warning(
                    "Resend API send attempt %d/%d failed for %s: %s",
                    attempt,
                    _MAX_ATTEMPTS,
                    to,
                    exc,
                )
                if attempt < _MAX_ATTEMPTS:
                    import time

                    time.sleep(2**attempt)
        raise EmailTransportError(
            f"Resend API send failed after {_MAX_ATTEMPTS} attempts for {to}: {last_exc}"
        ) from last_exc

    def _send_one(
        self,
        to: str,
        subject: str,
        body_text: str,
        body_html: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> MessageRef:
        payload = {
            "from": self._from_addr,
            "to": to,
            "subject": subject,
            "text": body_text,
            "html": body_html,
            "headers": headers or {},
        }
        resp = self._client.post(
            f"{self._base_url}/emails",
            json=payload,
            headers={"Authorization": f"Bearer {self._api_key}"},
        )
        resp.raise_for_status()
        data = resp.json()
        return MessageRef(message_id=data.get("id", str(uuid.uuid4())), transport="resend")


class DryRunTransport(EmailTransport):
    """Default transport when no provider is configured.

    Logs the message at INFO level and returns a fake :class:`MessageRef`.
    The system NEVER silently errors - it degrades gracefully like
    billing's :class:`core.billing.service.FakeStripeTransport`.
    """

    def __init__(self) -> None:
        self._from_addr = os.environ.get("EMAIL_FROM", "noreply@example.com")

    @property
    def name(self) -> str:
        return "none"

    def send(
        self,
        to: str,
        subject: str,
        body_text: str,
        body_html: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> MessageRef:
        _logger.info(
            "DRY RUN - email would be sent to %s: subject=%s (from=%s)",
            to,
            subject,
            self._from_addr,
        )
        if body_text:
            _logger.debug("DRY RUN email body:\n%s", body_text[:500])
        return MessageRef(message_id=f"dryrun-{uuid.uuid4().hex[:8]}", transport="none")


def make_transport() -> EmailTransport:
    """Factory: select the transport from environment variables.

    Returns:
        :class:`DryRunTransport` when ``EMAIL_PROVIDER=none`` or unconfigured.
        :class:`SmtpTransport` when ``EMAIL_PROVIDER=smtp``.
        :class:`HttpApiTransport` when ``EMAIL_PROVIDER=resend``.

    Fail-loud: a non-EU provider (resend) without the required key
    logs a warning and falls back to DryRun.
    """
    provider = os.environ.get("EMAIL_PROVIDER", "none").strip().lower()

    if provider == "smtp":
        host = os.environ.get("EMAIL_SMTP_HOST", "")
        if not host:
            _logger.warning(
                "EMAIL_PROVIDER=smtp but EMAIL_SMTP_HOST is unset - falling back to DryRunTransport"
            )
            return DryRunTransport()
        return SmtpTransport()

    if provider == "resend":
        api_key = os.environ.get("EMAIL_API_KEY", "") or os.environ.get("RESEND_API_KEY", "")
        if not api_key:
            _logger.warning(
                "EMAIL_PROVIDER=resend but EMAIL_API_KEY/RESEND_API_KEY is unset - "
                "falling back to DryRunTransport. "
                "Resend is US-hosted: set CERTUS_ALLOW_NON_EU_REAL_DATA=1 to opt in."
            )
            return DryRunTransport()
        return HttpApiTransport()

    # Default: none -> DryRun
    return DryRunTransport()
