"""Microsoft connector: Outlook mail send + Graph calendar events.

Documented public API (Microsoft Graph v1.0): ``/me/sendMail`` and
``/me/events`` - both JSON POSTs.
"""

from __future__ import annotations

from typing import Any

from core.integrations.base import IntegrationError, IntegrationTransport

PROVIDER = "microsoft"

SEND_MAIL_URL = "https://graph.microsoft.com/v1.0/me/sendMail"
CREATE_EVENT_URL = "https://graph.microsoft.com/v1.0/me/events"


def send_email(
    request: IntegrationTransport, *, to: str, subject: str, body: str
) -> dict[str, Any]:
    """Send one RFQ email via Outlook (Graph)."""
    status, _resp = request(
        "POST",
        SEND_MAIL_URL,
        json_override={
            "message": {
                "subject": subject,
                "body": {"contentType": "Text", "content": body},
                "toRecipients": [{"emailAddress": {"address": to}}],
            },
            "saveToSentItems": True,
        },
    )
    if status >= 300:
        raise IntegrationError(PROVIDER, status, "outlook_send_failed")
    # Graph returns 202 Accepted with an empty body on success
    return {"accepted": status in (200, 202)}


def create_deadline_event(
    request: IntegrationTransport, *, title: str, deadline_iso: str, description: str = ""
) -> dict[str, Any]:
    date = deadline_iso[:10]
    status, resp = request(
        "POST",
        CREATE_EVENT_URL,
        json_override={
            "subject": title,
            "body": {"contentType": "Text", "content": description},
            "start": {"dateTime": f"{date}T08:00:00", "timeZone": "UTC"},
            "end": {"dateTime": f"{date}T09:00:00", "timeZone": "UTC"},
            "isReminderOn": False,
        },
    )
    if status >= 300:
        raise IntegrationError(PROVIDER, status, "calendar_create_failed")
    return {"event_id": resp.get("id", ""), "web_link": resp.get("webLink", "")}


def sync_deadlines(request: IntegrationTransport, deadlines: list[dict]) -> list[dict[str, Any]]:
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
