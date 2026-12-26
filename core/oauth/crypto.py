"""Token encryption at rest.

OAuth tokens are stored Fernet-encrypted (AES128-CBC + HMAC, versioned,
timestamped). The key comes from ``CERTUS_OAUTH_ENCRYPTION_KEY`` (a Fernet
key, urlsafe base64). When unset, a key is DERIVED from ``SECRET_KEY`` so dev/
test work without extra setup while production can pin a dedicated key -
rotation is then an env change, not a data migration.

Never commit a real key. Generate with:
``python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"``
"""

from __future__ import annotations

import base64
import hashlib
import os
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from cryptography.fernet import Fernet as _Fernet

__all__ = ["EncryptionUnavailableError", "decrypt_secret", "encrypt_secret", "fernet_from_env"]


class EncryptionUnavailableError(RuntimeError):
    """No encryption material configured - refuse to store plaintext."""


class _FernetLike(Protocol):
    """Structural type for the lazily-imported Fernet (dynamic boundary)."""

    def encrypt(self, data: bytes) -> bytes: ...
    def decrypt(self, token: bytes) -> bytes: ...


def _derive_from_secret(secret: str) -> bytes:
    return base64.urlsafe_b64encode(hashlib.sha256(("oauth-tokens:" + secret).encode()).digest())


def fernet_from_env(env: dict[str, str] | None = None) -> _FernetLike:
    """Build a Fernet from CERTUS_OAUTH_ENCRYPTION_KEY > SECRET_KEY."""
    source = os.environ if env is None else env

    class _Lazy:  # avoid importing cryptography until actually needed
        def __init__(self, key_material: bytes) -> None:
            self._key: bytes = key_material
            self._f: _Fernet | None = None

        def _impl(self) -> _Fernet:
            if self._f is None:
                from cryptography.fernet import Fernet as _F

                self._f = _F(self._key)
            assert self._f is not None  # set immediately above
            return self._f

        def encrypt(self, data: bytes) -> bytes:
            return self._impl().encrypt(data)

        def decrypt(self, token: bytes) -> bytes:
            return self._impl().decrypt(token)

    explicit = source.get("CERTUS_OAUTH_ENCRYPTION_KEY", "").strip()
    if explicit:
        return _Lazy(explicit.encode())
    secret = source.get("SECRET_KEY", "").strip()
    if not secret:
        raise EncryptionUnavailableError("set CERTUS_OAUTH_ENCRYPTION_KEY or SECRET_KEY")
    return _Lazy(_derive_from_secret(secret))


def encrypt_secret(plaintext: str, env: dict[str, str] | None = None) -> str:
    return fernet_from_env(env).encrypt(plaintext.encode()).decode()


def decrypt_secret(ciphertext: str, env: dict[str, str] | None = None) -> str:
    return fernet_from_env(env).decrypt(ciphertext.encode()).decode()
