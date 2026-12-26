"""Vault + ingestion governance (ARCHITECTURE_v3.1 D3/D4, WS-2)."""

from __future__ import annotations

from domains.construction.vault.embedding import EMBEDDING_DIM, cosine, embed_text
from domains.construction.vault.ingestion import (
    BpiIndex,
    IngestReport,
    PositionInput,
    Provenance,
    StaticIndex,
    ValorizationIndex,
    Valorizer,
    ingest_positions,
    quality_flags_for,
)
from domains.construction.vault.repository import VaultRepository

__all__ = [
    "EMBEDDING_DIM",
    "BpiIndex",
    "IngestReport",
    "PositionInput",
    "Provenance",
    "StaticIndex",
    "ValorizationIndex",
    "Valorizer",
    "VaultRepository",
    "cosine",
    "embed_text",
    "ingest_positions",
    "quality_flags_for",
]
