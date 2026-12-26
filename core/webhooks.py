"""Outbound webhooks (M2): signed event delivery to per-tenant endpoints.

When the pipeline reaches a lifecycle stage (``EVENT_TYPES``) the API calls
:func:`emit`, which fans the event out to every enabled webhook endpoint of
the org whose event filter matches (an EMPTY ``events`` list subscribes to
ALL events). Deliveries are:

- **signed**: ``HMAC-SHA256(secret, exact_body)`` -> ``X-Certus-Signature:
  sha256=<hex>``, plus ``X-Certus-Event``/``X-Certus-Event-Id``/
  ``X-Certus-Timestamp`` headers so receivers can verify authenticity and
  replay-freshness;
- **retried**: up to 3 attempts with a short backoff (0.2s / 0.5s) and a
  ~2s per-attempt timeout;
- **best-effort**: every failure is logged and recorded on the webhook row
  (``last_status``/``last_error``/``delivery_count``) but NEVER propagates -
  one bad endpoint must not affect the pipeline, the request, or the other
  endpoints;
- **demo-gated**: ``demo_mode=True`` returns immediately (no external sends
  in demo, consistent with the existing demo gating).

Bounded by construction: ``emit`` worst case is
``webhooks x attempts x (timeout + backoff)`` - acceptable for the first
version. A background fan-out worker (job queue + per-endpoint concurrency)
is the documented future option once delivery volume justifies it.

Pure SQLAlchemy + stdlib + httpx (the single ``_post`` seam is the ONLY
network touchpoint - tests monkeypatch it), like core/api_keys.py.
German error messages: user-visible strings in this repo are German-first.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import socket
import time
import uuid as _uuid_mod
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from db.models import Webhook
from spec.contracts.base import utc_now

__all__ = [
    "EVENT_TYPES",
    "TEST_EVENT",
    "WebhookError",
    "emit",
    "emit_test",
    "validate_url",
]

logger = logging.getLogger(__name__)

#: Pipeline lifecycle stages Certus pushes (routes hook these AFTER the
#: transition succeeded - failed transitions never emit).
EVENT_TYPES: tuple[str, ...] = (
    "tender.ingested",
    "pipeline.dispatched",
    "pipeline.replies_ingested",
    "pipeline.reconciled",
    "pipeline.gate_passed",
    "pipeline.gate_halted",
    "pipeline.exported",
)

#: The connectivity probe event (POST /api/v1/webhooks/{id}/test) - delivered
#: directly to ONE endpoint regardless of its event filter.
TEST_EVENT = "test.ping"

#: Delivery knobs (module-level so tests can tighten them).
_MAX_ATTEMPTS = 3
_TIMEOUT_SECONDS = 2.0
_BACKOFF_SECONDS: tuple[float, ...] = (0.2, 0.5)


class WebhookError(ValueError):
    """Base error for webhook misuse (German message; 4xx at the API)."""


def validate_url(url: str) -> str:
    """Normalise/validate a callback URL: must be an http(s) address.

    F17 (security-testing 2026-09-20): SSRF blocklist - literal private,
    loopback, link-local (incl. 169.254.169.254 cloud metadata), reserved,
    unspecified and multicast targets are refused, and DNS names whose
    CURRENT resolution lands in that space are refused too. Unresolvable
    names stay accepted at creation time (the receiver may be briefly down);
    every delivery re-validates in :func:`_assert_safe_target` where the DNS
    state is current, so a name that later resolves into private space is
    blocked before the POST. Residual: DNS-rebinding between validation and
    connect requires an egress proxy to close fully (documented in the
    module docstring of this fix).
    """
    clean = (url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise WebhookError("URL muss eine gueltige http(s)-Adresse sein.")
    if len(clean) > 512:
        raise WebhookError("URL darf maximal 512 Zeichen lang sein.")
    reason = _blocked_target_reason(parsed.hostname or "")
    if reason:
        raise WebhookError(reason)
    return clean


#: Characters that can appear in an obfuscated numeric IP encoding
#: (``127.1``, ``2130706433``, ``0x7f000001``, ``0177.0.0.1``, hex octets).
_HEX_DOT_CHARS = frozenset("0123456789abcdefABCDEF.xX")


def _addr_blocked(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True when the address lives in non-routable/forbidden space."""
    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_unspecified
        or addr.is_multicast
    )


def _blocked_target_reason(host: str) -> str | None:
    """German reason when ``host`` targets forbidden address space, else None."""
    host = host.strip().strip("[]").rstrip(".")
    if not host:
        return "URL muss eine gueltige http(s)-Adresse sein."
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        # Not a plain IP literal - could be a DNS name or an obfuscated
        # numeric encoding. Obfuscated encodings never resolve to a real
        # domain, so refuse them outright; DNS names are resolved and any
        # answer in forbidden space blocks the WHOLE name (fail closed - the
        # caller does not control which record the server's resolver picks).
        if all(c in _HEX_DOT_CHARS for c in host):
            return "URL-Ziel ist eine obfusizierte IP-Adresse."
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError:
            # Unresolvable right now: allow (delivery re-checks with fresh DNS).
            return None
        for info in infos:
            try:
                addr = ipaddress.ip_address(info[4][0])
            except ValueError:
                continue
            if _addr_blocked(addr):
                return "URL-Ziel zeigt auf eine private/verbotene Adresse."
        return None
    if _addr_blocked(addr):
        return "URL-Ziel zeigt auf eine private/verbotene Adresse."
    return None


def _assert_safe_target(url: str) -> None:
    """Reject delivery to a forbidden target (F17 enforcement at send time).

    Raises ``WebhookError`` so the delivery attempt is aborted BEFORE any
    network I/O; the caller records it like any transport failure.
    """
    parsed = urlparse(url or "")
    reason = _blocked_target_reason(parsed.hostname or "")
    if reason:
        raise WebhookError(reason)


def _sign(secret: str, body: str) -> str:
    """HMAC-SHA256 over the EXACT body that goes on the wire."""
    digest = hmac.new(secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _serialize(envelope: dict[str, Any]) -> str:
    """Deterministic JSON body (the signed bytes == the sent bytes)."""
    return json.dumps(envelope, ensure_ascii=False, default=str, sort_keys=True)


def _build_headers(
    *, signature: str, event_type: str, event_id: str, timestamp: int
) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-Certus-Signature": signature,
        "X-Certus-Event": event_type,
        "X-Certus-Event-Id": event_id,
        "X-Certus-Timestamp": str(timestamp),
    }


def _post(url: str, *, headers: dict[str, str], content: str, timeout: float) -> int:
    """One synchronous HTTP POST; returns the HTTP status code.

    Raises on transport failure (connection refused, DNS, timeout, ...).
    This is the ONLY network touchpoint - tests monkeypatch it.
    """
    import httpx

    response = httpx.post(url, headers=headers, content=content, timeout=timeout)
    return response.status_code


def _tenant_session(session_factory: Any, org_id: str) -> Session:
    """A session scoped to the org's tenant GUC (RLS posture like main.py)."""
    session: Session = session_factory()
    try:
        bind = getattr(session, "bind", None)
        if bind is not None and bind.dialect.name == "postgresql":
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(org_id)}
            )
    except Exception:
        logger.exception("webhook tenant scoping failed for org %s", org_id)
        session.rollback()
        raise
    return session


def _load_webhooks(session_factory: Any, org_id: str, event_type: str) -> list[dict[str, Any]]:
    """Enabled endpoints of this org matching ``event_type`` (empty = all)."""
    org_uuid = _uuid_mod.UUID(str(org_id))
    with _tenant_session(session_factory, org_id) as session:
        rows = session.scalars(
            select(Webhook).where(Webhook.org_id == org_uuid, Webhook.enabled.is_(True))
        ).all()
        hooks: list[dict[str, Any]] = []
        for row in rows:
            subscribed = list(row.events or [])
            if subscribed and event_type not in subscribed:
                continue
            hooks.append(
                {"id": str(row.id), "url": row.url, "secret": row.secret, "name": row.name}
            )
        return hooks


def _deliver(
    *,
    org_id: str,
    url: str,
    secret: str,
    event_type: str,
    pipeline_id: str | None,
    payload: dict[str, Any],
) -> tuple[bool, int | None, str, int]:
    """Deliver one signed event with retries.

    Returns ``(ok, status_code, error, attempts)``; never raises.
    """
    event_id = str(_uuid_mod.uuid4())
    timestamp = int(time.time())
    envelope: dict[str, Any] = {
        "event_id": event_id,
        "type": event_type,
        "org_id": org_id,
        "pipeline_id": pipeline_id,
        "occurred_at": utc_now().isoformat(),
        "data": payload,
    }
    body = _serialize(envelope)
    headers = _build_headers(
        signature=_sign(secret, body), event_type=event_type, event_id=event_id, timestamp=timestamp
    )
    error = ""
    status_code: int | None = None
    attempts = 0
    for attempt in range(_MAX_ATTEMPTS):
        attempts += 1
        try:
            # F17: enforce the SSRF blocklist at send time (fresh DNS) so a
            # stored URL that now resolves into private space never POSTs.
            _assert_safe_target(url)
            status_code = _post(url, headers=headers, content=body, timeout=_TIMEOUT_SECONDS)
            if 200 <= status_code < 300:
                return True, status_code, "", attempts
            error = f"HTTP {status_code}"
            logger.warning("webhook %s -> %s answered %s", event_type, url, status_code)
        except Exception as exc:  # noqa: BLE001 - transport failure is data here
            error = str(exc) or type(exc).__name__
            logger.warning("webhook %s -> %s failed: %s", event_type, url, error)
        if attempt < _MAX_ATTEMPTS - 1 and _BACKOFF_SECONDS:
            time.sleep(_BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)])
    return False, status_code, error, attempts


def _record_stats(
    session_factory: Any,
    org_id: str,
    webhook_id: str,
    *,
    attempts: int,
    ok: bool,
    error: str,
) -> None:
    """Best-effort bookkeeping on the webhook row (never raises)."""
    try:
        with _tenant_session(session_factory, org_id) as session:
            row = session.get(Webhook, _uuid_mod.UUID(webhook_id))
            if row is None:
                return
            row.delivery_count = int(row.delivery_count or 0) + attempts
            if ok:
                row.last_delivered_at = utc_now()
                row.last_status = "ok"
                row.last_error = None
            else:
                row.last_status = "error"
                row.last_error = error[:500] if error else None
            session.commit()
    except Exception:
        logger.exception("webhook stats update failed for %s", webhook_id)


def emit(
    session_factory: Any,
    *,
    org_id: str,
    event_type: str,
    pipeline_id: str | None,
    payload: dict[str, Any],
    demo_mode: bool = False,
) -> None:
    """Fan one lifecycle event out to the org's matching webhooks.

    Best-effort by contract: this function NEVER raises - a bad endpoint
    costs retries and a log line, nothing else. In demo mode it returns
    immediately (no external sends). Bounded worst case:
    ``webhooks x attempts x (timeout + backoff)``; a background fan-out
    worker is the documented future option.
    """
    if demo_mode:
        return
    try:
        hooks = _load_webhooks(session_factory, org_id, event_type)
    except Exception:
        logger.exception("webhook fan-out aborted for org %s (%s)", org_id, event_type)
        return
    for hook in hooks:
        try:
            ok, _status, error, attempts = _deliver(
                org_id=str(org_id),
                url=hook["url"],
                secret=hook["secret"],
                event_type=event_type,
                pipeline_id=pipeline_id,
                payload=payload,
            )
            _record_stats(
                session_factory, org_id, hook["id"], attempts=attempts, ok=ok, error=error
            )
        except Exception:
            logger.exception("webhook delivery crashed for endpoint %s", hook.get("url"))


def emit_test(
    session_factory: Any,
    *,
    org_id: str,
    webhook_id: str,
    demo_mode: bool = False,
) -> dict[str, Any]:
    """Send a ``test.ping`` probe to ONE endpoint (regardless of filters).

    Returns a plain result dict: ``{"ok", "status_code", "error", "attempts"}``
    (``ok=False`` + error text in demo mode - no external sends, consistent
    with :func:`emit`). Unknown/foreign ids raise ``WebhookError``.
    """
    if demo_mode:
        return {
            "ok": False,
            "status_code": None,
            "error": "Demo-Modus: keine externen Zustellungen.",
            "attempts": 0,
        }
    org_uuid = _uuid_mod.UUID(str(org_id))
    with _tenant_session(session_factory, org_id) as session:
        row = session.get(Webhook, _uuid_mod.UUID(webhook_id))
        if row is None or str(row.org_id) != str(org_uuid):
            raise WebhookError("Webhook wurde nicht gefunden.")
        hook = {"id": str(row.id), "url": row.url, "secret": row.secret, "name": row.name}
    ok, status_code, error, attempts = _deliver(
        org_id=str(org_id),
        url=hook["url"],
        secret=hook["secret"],
        event_type=TEST_EVENT,
        pipeline_id=None,
        payload={"message": "Certus Webhook-Test"},
    )
    _record_stats(session_factory, org_id, hook["id"], attempts=attempts, ok=ok, error=error)
    return {"ok": ok, "status_code": status_code, "error": error, "attempts": attempts}
