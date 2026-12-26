"""Live-position interface stub (ARCHITECTURE_v3.1 D1, WS-4).

D1: v1 = GAEB file exchange (ship; connector exists). Plug-in SDK only where
a vendor offers a real SDK. The live-position interface is STUBBED NOW so
later providers (marketplaces, ERP live feeds) plug in without changing the
pricing pipeline's contract. Nothing here performs network I/O.
"""

from __future__ import annotations

from typing import Protocol

from domains.construction.vault import PositionInput


class LivePositionSource(Protocol):
    """The contract a live integration fulfils (D1 interface stub)."""

    def fetch_positions(self, tender_ref: str) -> list[PositionInput]: ...


class NotImplementedLiveSource:
    """Placeholder raising a precise error (the stub IS the deliverable).

    Deliberately NOT a silent empty source: a caller wired against a
    non-existent live feed must fail loudly, not price against nothing.
    """

    def __init__(self, provider: str) -> None:
        self.provider = provider

    def fetch_positions(self, tender_ref: str) -> list[PositionInput]:
        raise NotImplementedError(
            "live-position source is a stub (D1): v1 integration is GAEB file "
            f"exchange; provider {self.provider!r} has no live implementation yet"
        )


def live_source(provider: str | None) -> LivePositionSource:
    """Resolve a live source by provider name (registry hook).

    No providers exist in this build (NON-GOAL: live SAP/DATEV, plug-in SDK);
    every name resolves to the loud stub so wiring errors surface early.
    """
    return NotImplementedLiveSource(provider or "unspecified")


__all__ = ["LivePositionSource", "NotImplementedLiveSource", "live_source"]
