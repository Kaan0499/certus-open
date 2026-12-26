"""Integration layer (ARCHITECTURE_v3.1 D1/D11, WS-4).

v1 integration = GAEB file exchange (ship; the connector exists:
``domains/construction/connectors/connector_gaeb.py``). This package holds
the live-position interface STUB (D1: "Live-position interface stub now")
and the data-strategy events capture layer (D11).
"""

from __future__ import annotations

from domains.construction.integration.events import (
    feedback_loop,
    record_accept,
    record_edit,
    record_flag,
    record_suggestion,
)
from domains.construction.integration.live_position import (
    LivePositionSource,
    NotImplementedLiveSource,
    live_source,
)

__all__ = [
    "LivePositionSource",
    "NotImplementedLiveSource",
    "feedback_loop",
    "live_source",
    "record_accept",
    "record_edit",
    "record_flag",
    "record_suggestion",
]
