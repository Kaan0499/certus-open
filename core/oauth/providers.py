"""Provider registry: endpoints + scopes + env seams per provider.

A provider is "configured" when its ``*_CLIENT_ID``/``*_CLIENT_SECRET`` env
pair is present. Nothing here performs network I/O - the client module does,
through a transport that tests replace.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    display_name: str
    authorize_url: str
    token_url: str
    scopes: tuple[str, ...]
    client_id_env: str
    client_secret_env: str
    #: documented default; overridable via <NAME>_REDIRECT_URI
    default_redirect_path: str = "/api/v1/integrations/callback"
    supports_pkce: bool = True

    def redirect_uri(self, base_url: str) -> str:
        custom = os.environ.get(self.name.upper().replace("-", "_") + "_REDIRECT_URI", "").strip()
        if custom:
            return custom
        return base_url.rstrip("/") + self.default_redirect_path

    @property
    def client_id(self) -> str:
        return os.environ.get(self.client_id_env, "").strip()

    @property
    def client_secret(self) -> str:
        return os.environ.get(self.client_secret_env, "").strip()

    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)


PROVIDERS: dict[str, ProviderConfig] = {
    # --- Google: Gmail (RFQ dispatch email) + Calendar (deadlines) ---------
    "google": ProviderConfig(
        name="google",
        display_name="Google Workspace",
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        scopes=(
            "openid",
            "email",
            "profile",
            "https://www.googleapis.com/auth/gmail.send",
            "https://www.googleapis.com/auth/calendar.events",
        ),
        client_id_env="GOOGLE_CLIENT_ID",
        client_secret_env="GOOGLE_CLIENT_SECRET",
    ),
    # --- Microsoft: Outlook mail + calendar ------------------------------
    "microsoft": ProviderConfig(
        name="microsoft",
        display_name="Microsoft 365",
        authorize_url=("https://login.microsoftonline.com/common/oauth2/v2.0/authorize"),
        token_url=("https://login.microsoftonline.com/common/oauth2/v2.0/token"),
        scopes=(
            "offline_access",
            "Mail.Send",
            "Calendars.ReadWrite",
            "User.Read",
        ),
        client_id_env="MICROSOFT_CLIENT_ID",
        client_secret_env="MICROSOFT_CLIENT_SECRET",
    ),
    # --- Salesforce: supplier contacts <-> CRM accounts -------------------
    "salesforce": ProviderConfig(
        name="salesforce",
        display_name="Salesforce",
        authorize_url="https://login.salesforce.com/services/oauth2/authorize",
        token_url="https://login.salesforce.com/services/oauth2/token",
        scopes=("api", "refresh_token"),
        client_id_env="SALESFORCE_CLIENT_ID",
        client_secret_env="SALESFORCE_CLIENT_SECRET",
        supports_pkce=False,  # SF web-flow uses consumer secret; PKCE optional
    ),
    # --- HubSpot: supplier contacts <-> CRM --------------------------------
    "hubspot": ProviderConfig(
        name="hubspot",
        display_name="HubSpot",
        authorize_url="https://app.hubspot.com/oauth/authorize",
        token_url="https://api.hubapi.com/oauth/v1/token",
        scopes=("crm.objects.contacts.write", "crm.objects.contacts.read"),
        client_id_env="HUBSPOT_CLIENT_ID",
        client_secret_env="HUBSPOT_CLIENT_SECRET",
        supports_pkce=False,
    ),
}

#: capabilities each connector exposes (drives the connect UI + sync jobs)
PROVIDER_CAPABILITIES = {
    "google": ("email_send", "calendar_write"),
    "microsoft": ("email_send", "calendar_write"),
    "salesforce": ("contacts_sync",),
    "hubspot": ("contacts_sync",),
}


def get_provider(name: str) -> ProviderConfig | None:
    return PROVIDERS.get(name)


def configured_providers() -> list[str]:
    return [n for n, p in PROVIDERS.items() if p.is_configured()]


__all__ = [
    "PROVIDERS",
    "PROVIDER_CAPABILITIES",
    "ProviderConfig",
    "configured_providers",
    "get_provider",
]
