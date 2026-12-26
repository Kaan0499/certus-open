"""Google connector: Gmail send (RFQ dispatch) + Calendar deadlines.

Documented public APIs (no SDK): Gmail ``users.messages.send`` and Calendar
``events.insert``, both simple JSON POSTs against googleapis.com.
"""

from __future__ import annotations

import base64
from typing import Any

from core.integrations.base import IntegrationError, IntegrationTransport

PROVIDER = "google"

GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
CALENDAR_INSERT_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def send_email(
    request: IntegrationTransport,
    *,
    to: str,
    subject: str,
    body: str,
    thread_ref: str | None = None,
) -> dict[str, Any]:
    """Send one RFQ email via Gmail. Returns the Gmail message id."""
    status, resp = request(
        "POST",
        GMAIL_SEND_URL,
        json={"threadId": thread_ref} if thread_ref else None,
        json_override={
            "raw": _b64url(
                f"To: {to}\r\nSubject: {subject}\r\n"
                f"Content-Type: text/plain; charset=UTF-8\r\n\r\n{body}".encode()
            ),
        },
    )
    if status >= 300:
        raise IntegrationError(PROVIDER, status, "gmail_send_failed")
    return {"message_id": resp.get("id", ""), "thread_id": resp.get("threadId", "")}


def create_deadline_event(
    request: IntegrationTransport, *, title: str, deadline_iso: str, description: str = ""
) -> dict[str, Any]:
    """Create an all-day event on the org's primary calendar for a deadline."""
    date = deadline_iso[:10]
    status, resp = request(
        "POST",
        CALENDAR_INSERT_URL,
        json_override={
            "summary": title,
            "description": description,
            "start": {"date": date},
            "end": {"date": date},
            "transparency": "transparent",
        },
    )
    if status >= 300:
        raise IntegrationError(PROVIDER, status, "calendar_insert_failed")
    return {"event_id": resp.get("id", ""), "html_link": resp.get("htmlLink", "")}


def sync_deadlines(request: IntegrationTransport, deadlines: list[dict]) -> list[dict[str, Any]]:
    """Bulk helper: [{'title', 'deadline' (ISO), 'description'?}, ...]."""
    out = []
    for d in deadlines:
        out.append(
            create_deadline_event(
                request,
                title=d["title"],
                deadline_iso=d["deadline"],
                description=d.get("description", ""),
            )
        )
    return out
