"""Generic OAuth2 authorization-code client (PKCE + refresh).

The ONLY network primitive is :class:`OAuthTransport` - one callable posting
the token form payload and returning the provider's JSON. Tests inject a
fake; production wires httpx. Nothing else in Certus touches ``httpx`` for
OAuth, so recorded/mocked transports fully exercise the logic.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.oauth.providers import ProviderConfig

__all__ = [
    "OAuthClient",
    "OAuthError",
    "OAuthTransport",
    "TokenPair",
    "create_state",
    "generate_pkce_pair",
    "verify_and_parse_state",
]

#: (token_url, form) -> JSON dict. The only network primitive the client uses.
OAuthTransport = Callable[[str, dict[str, str]], dict[str, Any]]


class OAuthError(Exception):
    """Typed OAuth failure."""


@dataclass
class TokenPair:
    access_token: str
    refresh_token: str | None
    expires_at: float  # unix seconds
    scope: str = ""
    raw: dict | None = None


def generate_pkce_pair() -> tuple[str, str]:
    """(code_verifier, code_challenge) per RFC 7636 S256."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return verifier, challenge


_STATE_SECRET_ENV = "CERTUS_OAUTH_STATE_SECRET"


def _state_secret() -> bytes:
    explicit = os.environ.get(_STATE_SECRET_ENV, "").strip()
    if explicit:
        return explicit.encode()
    secret = os.environ.get("SECRET_KEY", "").strip()
    if not secret:
        raise OAuthError("no state signing secret configured")
    return ("oauth-state:" + secret).encode()


def create_state(org_id: str, provider: str, *, now: float | None = None) -> str:
    """HMAC-signed, short-lived state (CSRF + tenant binding)."""
    ts = int(now if now is not None else time.time())
    body = base64.urlsafe_b64encode(
        json.dumps({"o": org_id, "p": provider, "t": ts}).encode()
    ).decode()
    sig = hmac.new(_state_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_and_parse_state(
    state: str, *, max_age_seconds: int = 600, now: float | None = None
) -> tuple[str, str]:
    """Return (org_id, provider) or raise OAuthError."""
    try:
        body, sig = state.rsplit(".", 1)
    except ValueError:
        raise OAuthError("malformed_state") from None
    expected = hmac.new(_state_secret(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise OAuthError("bad_state_signature")
    try:
        parsed = json.loads(base64.urlsafe_b64decode(body.encode()))
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(f"malformed_state:{exc}") from None
    ts = int(parsed.get("t", 0))
    current = now if now is not None else time.time()
    if abs(current - ts) > max_age_seconds:
        raise OAuthError("state_expired")
    return str(parsed.get("o", "")), str(parsed.get("p", ""))


class OAuthClient:
    """Authorization-code flow against any ProviderConfig."""

    def __init__(self, transport: OAuthTransport) -> None:
        self._transport = transport  # (token_url, form: dict) -> dict JSON

    # -- step 1: build the consent redirect ---------------------------------
    def build_authorization_url(
        self,
        cfg: ProviderConfig,
        *,
        redirect_uri: str,
        state: str,
        pkce_verifier: str | None = None,
    ) -> str:
        from urllib.parse import urlencode

        params: dict[str, str] = {
            "response_type": "code",
            "client_id": cfg.client_id,
            "redirect_uri": redirect_uri,
            "scope": " ".join(cfg.scopes),
            "state": state,
            # refresh tokens without re-consent where the provider supports it
            "access_type": "offline",
            "prompt": "consent",
        }
        if cfg.supports_pkce:
            if not pkce_verifier:
                raise OAuthError("pkce_required")
            _, challenge = (
                None,
                base64.urlsafe_b64encode(hashlib.sha256(pkce_verifier.encode()).digest())
                .decode()
                .rstrip("="),
            )
            params["code_challenge"] = challenge
            params["code_challenge_method"] = "S256"
        return f"{cfg.authorize_url}?{urlencode(params)}"

    # -- step 2: exchange the returned code ----------------------------------
    def exchange_code(
        self,
        cfg: ProviderConfig,
        *,
        code: str,
        redirect_uri: str,
        verifier: str | None = None,
    ) -> TokenPair:
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": cfg.client_id,
            "client_secret": cfg.client_secret,
        }
        if cfg.supports_pkce:
            form["code_verifier"] = verifier or ""
        return self._token_request(cfg, form)

    # -- maintenance: silent refresh ------------------------------------------
    def refresh(self, cfg: ProviderConfig, *, refresh_token: str) -> TokenPair:
        return self._token_request(
            cfg,
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": cfg.client_id,
                "client_secret": cfg.client_secret,
            },
        )

    # -- internals -------------------------------------------------------------
    def _token_request(self, cfg: ProviderConfig, form: dict[str, str]) -> TokenPair:
        try:
            resp = self._transport(cfg.token_url, form)
        except Exception as exc:  # noqa: BLE001 - transport failures are typed
            raise OAuthError(f"transport_error:{exc}") from None
        if not isinstance(resp, dict):
            raise OAuthError("malformed_token_response")
        if "error" in resp:
            raise OAuthError(f"provider_error:{resp['error']}")
        access = resp.get("access_token")
        if not access:
            raise OAuthError("missing_access_token")
        expires_in = int(resp.get("expires_in", 3600) or 3600)
        return TokenPair(
            access_token=str(access),
            refresh_token=resp.get("refresh_token"),
            expires_at=time.time() + expires_in,
            scope=str(resp.get("scope", "")),
            raw=resp,
        )
