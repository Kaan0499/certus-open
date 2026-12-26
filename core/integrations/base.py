"""Domain sync logic for the WS-2 connectors.

Every client function takes an ``request`` callable::

    request(method, url, *, json=None, params=None) -> (status:int, body:dict)

Production binds it to httpx with the org's decrypted access token; tests bind
a recording fake. Mapping rules:

- supplier contacts  <-> CRM contacts (Salesforce/HubSpot upsert)
- RFQ dispatch       <-> email send   (Gmail/Outlook)
- tender deadlines   <-> calendar     (Google Calendar / Microsoft Graph)

Typed failures only - a non-2xx becomes :class:`IntegrationError` with the
provider status; nothing is swallowed.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

__all__ = ["IntegrationError", "IntegrationTransport"]

#: The request seam every connector function accepts::
#:
#:     request(method, url, *, json=None, params=None) -> (status:int, body:dict)
#:
#: Production binds it to httpx (see ``transport.build_request``); tests bind a
#: recording fake. ``json_override`` is a Certus extension some connectors use.
IntegrationTransport = Callable[..., tuple[int, dict[str, Any]]]


class IntegrationError(Exception):
    def __init__(self, provider: str, status: int, message: str = "") -> None:
        super().__init__(f"{provider}:{status}:{message}")
        self.provider = provider
        self.status = status
