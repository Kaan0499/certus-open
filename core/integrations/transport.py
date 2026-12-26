"""HTTP transport binding for live integration calls.

``build_request(access_token)`` returns the ``request(method, url, ...) ->
(status, body_json)`` callable every connector function accepts. Tests never
use this module - they bind recording fakes; this is the ONLY place Certus's
integration layer touches httpx.
"""

from __future__ import annotations

from typing import Any, cast

from core.integrations.base import IntegrationTransport

__all__ = ["build_request"]


def build_request(access_token: str) -> IntegrationTransport:
    def request(
        method: str,
        url: str,
        *,
        json: Any | None = None,
        params: dict[str, Any] | None = None,
        json_override: Any | None = None,
    ) -> tuple[int, dict[str, Any]]:
        import httpx

        headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
        payload = json_override if json_override is not None else json
        resp = httpx.request(
            method, url, json=payload, params=params, headers=headers, timeout=30.0
        )
        try:
            # JSON body shape is provider-defined; treat as an untyped mapping.
            body: dict[str, Any] = cast("dict[str, Any]", resp.json())
        except ValueError:
            body = {}
        return resp.status_code, body

    return request
