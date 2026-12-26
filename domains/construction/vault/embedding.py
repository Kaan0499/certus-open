"""Vault embedding stub (ARCHITECTURE_v3.1 D3/D4, WS-2).

``embed_text`` is a deterministic, dependency-free 384-dim hashed
bag-of-tokens embedding (L2-normalised) — good enough for lexical cosine
similarity in the skeleton retrieval and 100% reproducible in tests.

OPEN (human): the production embedding model (EU-sovereign, behind the env
gateway, P4) plugs in HERE — same output contract ``list[float]`` of length
``EMBEDDING_DIM``; the schema and retrieval code do not change.
"""

from __future__ import annotations

import hashlib
import math
import re

from db.base import EMBEDDING_DIM

_TOKEN_RE = re.compile(r"[a-zäöüß0-9]+", re.IGNORECASE)


def embed_text(text: str, *, dim: int = EMBEDDING_DIM) -> list[float]:
    """Deterministic hashed bag-of-tokens embedding (L2-normalised)."""
    vector = [0.0] * dim
    for token in _TOKEN_RE.findall(text):
        digest = int(hashlib.sha256(token.lower().encode("utf-8")).hexdigest(), 16)
        idx = digest % dim
        sign = 1.0 if (digest >> 8) & 1 else -1.0
        vector[idx] += sign
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [round(v / norm, 6) for v in vector]


def cosine(a: list[float] | None, b: list[float] | None) -> float:
    """Cosine similarity tolerating None/length mismatch (returns 0.0)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


__all__ = ["EMBEDDING_DIM", "cosine", "embed_text"]
