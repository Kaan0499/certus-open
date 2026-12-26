"""HubSpot connector: supplier contacts <-> CRM (CRM v3, documented).

``POST /crm/v3/objects/contacts`` with ``idProperty=certus_ref`` performs an
upsert when the property is registered as a unique external id.
"""

from __future__ import annotations

from typing import Any, cast

from core.integrations.base import IntegrationError, IntegrationTransport

PROVIDER = "hubspot"

UPSERT_URL = "https://api.hubapi.com/crm/v3/objects/contacts"


def upsert_contact(
    request: IntegrationTransport, *, external_id: str, name: str, email: str, company: str
) -> dict[str, Any]:
    status, resp = request(
        "POST",
        UPSERT_URL,
        params={"idProperty": "certus_ref"},
        json_override={
            "properties": {
                "certus_ref": str(external_id),
                "firstname": (name or "").split(" ", 1)[0],
                "lastname": (name or "")[-1] or "-",
                "email": email,
                "company": company,
            }
        },
    )
    if status >= 300:
        raise IntegrationError(PROVIDER, status, "contact_upsert_failed")
    return {"contact_id": resp.get("id", "")}


def sync_supplier_contacts(
    request: IntegrationTransport, suppliers: list[dict]
) -> list[dict[str, Any]]:
    out = []
    for s in suppliers:
        # Preserve exact runtime behavior: a missing/None id is passed through
        # as-is and stringified later (str(None) -> "None") inside upsert_contact.
        out.append(
            upsert_contact(
                request,
                external_id=cast(str, s.get("id")),
                name=s.get("name", ""),
                email=s.get("email", ""),
                company=s.get("company", ""),
            )
        )
    return out
