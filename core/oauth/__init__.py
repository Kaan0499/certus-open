"""Certus OAuth2 connector framework (WS-2)."""

from core.oauth.client import (
    OAuthClient,
    OAuthError,
    TokenPair,
    create_state,
    generate_pkce_pair,
    verify_and_parse_state,
)
from core.oauth.crypto import (
    EncryptionUnavailableError,
    decrypt_secret,
    encrypt_secret,
)
from core.oauth.providers import (
    PROVIDER_CAPABILITIES,
    PROVIDERS,
    ProviderConfig,
    configured_providers,
    get_provider,
)

__all__ = [
    "PROVIDERS",
    "PROVIDER_CAPABILITIES",
    "EncryptionUnavailableError",
    "OAuthClient",
    "OAuthError",
    "ProviderConfig",
    "TokenPair",
    "create_state",
    "decrypt_secret",
    "encrypt_secret",
    "generate_pkce_pair",
    "get_provider",
    "verify_and_parse_state",
]
