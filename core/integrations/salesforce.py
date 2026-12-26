"""Salesforce connector: supplier contacts <-> CRM (REST API, documented).

Uses the standard REST API shapes: ``composite/sobjects/Account/ExtRef__c``
upsert semantics via PATCH on an external-id field. The instance URL comes
from the connection record (Salesforce returns ``instance_url`` at token
time), so it is passed per call instead of hardcoded.
"""

from __future__ import annotations

from typing import Any

from core.integrations.base import IntegrationError, IntegrationTransport

PROVIDER = "salesforce"


def _api(instance_url: str, path: str) -> str:
    return f"{instance_url.rstrip('/')}/services/data/v60.0/{path.lstrip('/')}"


def upsert_contact(
    request: IntegrationTransport,
    *,
    instance_url: str,
    external_id_field: str,
    external_id: str,
    first_name: str,
    last_name: str,
    email: str,
    company: str,
) -> dict[str, Any]:
    """Create-or-update one CRM contact keyed by the external id."""
    payload = {
        "FirstName": first_name,
        "LastName": last_name,
        "Email": email,
        "Account": {"Name": company} if company else None,
    }
    status, _resp = request(
        "PATCH",
        _api(instance_url, f"sobjects/Contact/{external_id_field}/{external_id}"),
        json_override={k: v for k, v in payload.items() if v},
    )
    if status >= 300:
        raise IntegrationError(PROVIDER, status, "contact_upsert_failed")
    return {"ok": True}


def sync_supplier_contacts(
    request: IntegrationTransport, *, instance_url: str, suppliers: list[dict]
) -> list[dict[str, Any]]:
    """Bulk helper. suppliers: [{'id','name','email','company'}, ...]."""
    out = []
    for s in suppliers:
        name_parts = (s.get("name") or "").split(" ", 1)
        out.append(
            upsert_contact(
                request,
                instance_url=instance_url,
                external_id_field="Certus_Ref__c",
                external_id=str(s.get("id")),
                first_name=name_parts[0] if len(name_parts) > 1 else "",
                last_name=name_parts[-1] or "-",
                email=s.get("email", ""),
                company=s.get("company", ""),
            )
        )
    return out
