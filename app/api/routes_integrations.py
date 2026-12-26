"""Integrations API (WS-2): connect provider flow + sync triggers.

All endpoints are org-scoped and gated behind the ``integrations`` feature
flag. The OAuth client/transport seams make the whole flow testable without
network: tests inject a fake token transport (app.state.oauth_transport) and
fake connector transports (app.state.connector_request).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from core.integrations.base import IntegrationError
from core.oauth.client import (
    OAuthClient,
    OAuthError,
    create_state,
    generate_pkce_pair,
    verify_and_parse_state,
)
from core.oauth.crypto import encrypt_secret
from core.oauth.providers import (
    PROVIDER_CAPABILITIES,
    PROVIDERS,
    get_provider,
)
from core.oauth.store import ConnectionStore

from .demo import DEMO_GATE_MESSAGE, is_demo
from .deps import auth_guard, get_session, get_tenant_id

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])


def _flag_on(request: Request, org_id: str) -> bool:
    return request.app.state.flags.is_enabled("integrations", org_id=str(org_id))


def _token_transport(request: Request) -> Callable[..., dict]:
    factory = getattr(request.app.state, "oauth_transport", None)
    if factory is not None:
        return factory()

    # live default: form-post via httpx (never used in tests)
    def _post(url: str, form: dict) -> dict:
        import httpx

        r = httpx.post(url, data=form, timeout=30.0)
        try:
            return r.json()
        except ValueError:
            return {"error": f"http_{r.status_code}"}

    return lambda: _post  # pragma: no cover


def _store(request: Request) -> ConnectionStore:
    return getattr(request.app.state, "oauth_store", None) or ConnectionStore()


def _base_url(request: Request, override: str = "") -> str:
    """Canonical redirect base for the OAuth flow (F13, security-testing 2026-09-20).

    F13 FIX: the redirect_uri is NEVER derived from client-supplied values.
    Before, the ``base_url`` query parameter and the ``Origin`` header could
    steer it, which let an attacker hand the provider an arbitrary
    redirect_uri (authorization-code interception / open-redirect family,
    CWE-601). Now the base comes from:
      1. ``CERTUS_OAUTH_REDIRECT_BASE`` (exact, operator-controlled) when set,
         or
      2. ``{scheme}://{Host}`` — scheme from the request URL only (the
         ``override`` argument and Origin are IGNORED; plain-http is refused
         outside local/dev/test so the callback never runs over cleartext).
    The registered provider callback must match, so both the connect and the
    callback steps resolve through this same function.
    """
    env_base = os.environ.get("CERTUS_OAUTH_REDIRECT_BASE", "").strip().rstrip("/")
    if env_base:
        return env_base
    scheme = request.url.scheme
    if scheme != "https":
        certus_env = os.environ.get("CERTUS_ENV", "").strip().lower()
        if certus_env not in ("", "local", "dev", "development", "test"):
            raise HTTPException(
                status_code=400,
                detail="OAuth redirect_uri erfordert HTTPS in dieser Umgebung.",
            )
    host = request.headers.get("host", "localhost")
    return f"{scheme}://{host}".rstrip("/")


@router.get("")
def list_integrations(
    request: Request,
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user=Depends(auth_guard),
):
    if not _flag_on(request, org_id):
        raise HTTPException(status_code=404, detail="Integrationen deaktiviert.")
    store = _store(request)
    out = []
    for name, cfg in PROVIDERS.items():
        conn = store.get(session, org_id, name)
        out.append(
            {
                "provider": name,
                "display_name": cfg.display_name,
                "configured": cfg.is_configured(),
                "capabilities": list(PROVIDER_CAPABILITIES.get(name, ())),
                "connection": {
                    "status": conn.status if conn else "disconnected",
                    "scope": conn.scope if conn else "",
                    "external_account_ref": conn.external_account_ref if conn else "",
                    "last_error": conn.last_error if conn else "",
                },
            }
        )
    return {"integrations": out}


@router.get("/{provider}/connect")
def start_connect(
    provider: str,
    request: Request,
    base_url: str = "",
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user=Depends(auth_guard),
):
    """Step 1 of the flow: the consent URL to redirect the browser to."""
    if is_demo(request):
        raise HTTPException(status_code=400, detail=DEMO_GATE_MESSAGE)
    if not _flag_on(request, org_id):
        raise HTTPException(status_code=404, detail="Integrationen deaktiviert.")
    cfg = get_provider(provider)
    if cfg is None:
        raise HTTPException(status_code=404, detail="Unbekannter Provider.")
    if not cfg.is_configured():
        raise HTTPException(
            status_code=409, detail=f"{cfg.client_id_env}/{cfg.client_secret_env} nicht gesetzt."
        )
    verifier = ""
    if cfg.supports_pkce:
        verifier, _challenge = generate_pkce_pair()
    state = create_state(str(org_id), provider)
    store = _store(request)
    if cfg.supports_pkce:
        store.mark_pending(session, org_id, provider, verifier_encrypted=encrypt_secret(verifier))
    else:
        store.mark_pending(session, org_id, provider, verifier_encrypted="")
    client = OAuthClient(_token_transport(request))
    url = client.build_authorization_url(
        cfg,
        redirect_uri=cfg.redirect_uri(_base_url(request, base_url)),
        state=state,
        pkce_verifier=verifier or None,
    )
    return {"provider": provider, "authorization_url": url}


@router.get("/callback/{provider}")
def oauth_callback(
    provider: str,
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    session: Session = Depends(get_session),
):
    """Step 2: the provider redirects here; exchange code for tokens."""
    if is_demo(request):
        raise HTTPException(status_code=400, detail=DEMO_GATE_MESSAGE)
    cfg = get_provider(provider)
    if cfg is None:
        raise HTTPException(status_code=404, detail="Unbekannter Provider.")
    if error:
        raise HTTPException(status_code=400, detail=f"Provider-Fehler: {error}")
    try:
        org_ref, state_provider = verify_and_parse_state(state)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if state_provider != provider or not code:
        raise HTTPException(status_code=400, detail="state/code mismatch")
    store = _store(request)
    try:
        verifier = store.take_verifier(session, org_ref, provider) if cfg.supports_pkce else ""
        client = OAuthClient(_token_transport(request))
        pair = client.exchange_code(
            cfg,
            code=code,
            redirect_uri=cfg.redirect_uri(_base_url(request, "")),
            verifier=verifier or None,
        )
    except OAuthError as exc:
        store.mark_error(session, org_ref, provider, str(exc))
        raise HTTPException(status_code=502, detail=str(exc)) from None
    from datetime import datetime

    expires_at = datetime.fromtimestamp(pair.expires_at, tz=UTC) if pair.expires_at else None
    store.mark_connected(
        session,
        org_ref,
        provider,
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        expires_at=expires_at,
        scope=pair.scope,
        external_account_ref=_account_ref(pair.raw),
    )
    return {"status": "connected", "provider": provider}


def _account_ref(raw: dict | None) -> str:
    raw = raw or {}
    return str(raw.get("instance_url") or raw.get("sub") or raw.get("hub_id") or "")


@router.post("/{provider}/disconnect")
def disconnect_provider(
    provider: str,
    request: Request,
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user=Depends(auth_guard),
):
    if not _flag_on(request, org_id):
        raise HTTPException(status_code=404, detail="Integrationen deaktiviert.")
    ok = _store(request).disconnect(session, org_id, provider)
    return {"provider": provider, "disconnected": ok}


@router.post("/{provider}/sync")
def run_sync(
    provider: str,
    body: dict,
    request: Request,
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user=Depends(auth_guard),
):
    """Run this connector's sync with the given payload.

    The payload shape depends on capability:
      - email_send:   {'to','subject','body'}
      - calendar_write:{'deadlines': [{'title','deadline'}, ...]}
      - contacts_sync: {'suppliers': [...], 'instance_url'?}
    Tests inject ``app.state.connector_request``; live uses the stored token.
    """
    if not _flag_on(request, org_id):
        raise HTTPException(status_code=404, detail="Integrationen deaktiviert.")
    cfg = get_provider(provider)
    if cfg is None:
        raise HTTPException(status_code=404, detail="Unbekannter Provider.")
    store = _store(request)
    token = store.access_token(session, org_id, provider)
    custom = getattr(request.app.state, "connector_request", None)
    if custom is not None:
        request_fn = custom(token)
    else:
        from core.integrations.transport import build_request

        request_fn = build_request(token)

    module = _connector_module(provider)
    caps = PROVIDER_CAPABILITIES.get(provider, ())
    results: dict = {}
    try:
        if "email_send" in caps and body.get("to"):
            results["email"] = module.send_email(
                request_fn,
                to=str(body["to"]),
                subject=str(body.get("subject", "")),
                body=str(body.get("body", "")),
            )
        if "calendar_write" in caps and body.get("deadlines"):
            results["calendar"] = module.sync_deadlines(
                request_fn, deadlines=list(body["deadlines"])
            )
        if "contacts_sync" in caps and body.get("suppliers") is not None:
            if provider == "salesforce":
                results["contacts"] = module.sync_supplier_contacts(
                    request_fn,
                    instance_url=str(body.get("instance_url", "")),
                    suppliers=list(body["suppliers"]),
                )
            else:
                results["contacts"] = module.sync_supplier_contacts(
                    request_fn, suppliers=list(body["suppliers"])
                )
    except IntegrationError as exc:
        store.mark_error(session, org_id, provider, str(exc))
        raise HTTPException(status_code=502, detail=str(exc)) from None
    if not results:
        raise HTTPException(status_code=422, detail="Nichts zu synchronisieren.")
    conn = store.get(session, org_id, provider)
    if conn is not None:
        from spec.contracts.base import utc_now

        conn.last_sync_at = utc_now()
    return {"provider": provider, "results": results}


def _connector_module(provider: str):
    if provider == "google":
        from core.integrations import google as module
    elif provider == "microsoft":
        from core.integrations import microsoft as module
    elif provider == "salesforce":
        from core.integrations import salesforce as module
    elif provider == "hubspot":
        from core.integrations import hubspot as module
    else:  # pragma: no cover
        raise HTTPException(status_code=404, detail="Unbekannter Provider.")
    return module


__all__ = ["router"]
