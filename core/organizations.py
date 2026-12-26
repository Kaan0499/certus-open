"""Org-level settings helpers.

The market attribute (P1a market switch) is an org SETTING, not a feature
flag (core/flags.py is boolean-only by design): it selects which procurement
market's domain knowledge applies (``"at"`` Austria | ``"de"`` Germany).
Default ``"at"`` so every existing org keeps the Austrian path.

The pricing preferences (plan §3.2) are org SETTINGS too: an optional
preferred atlas region (``DE`` | ``AT`` | ``BY``) and an optional preferred
atlas source tag (e.g. ``EXAMPLE``). Unset preferences resolve to the
market-derived region / the engine default source.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Organization
from db.models.enums import DEFAULT_MARKET, MARKETS

__all__ = [
    "DEFAULT_ATLAS_SOURCE",
    "DEFAULT_MARKET",
    "DEFAULT_PRICING_REGION",
    "MARKETS",
    "PRICING_REGIONS",
    "get_atlas_source",
    "get_org_market",
    "get_pricing_region",
]

#: Valid org pricing-region preference values (mirror of the pricing-reference
#: API's region gate: DE | AT | BY). Stored uppercase.
PRICING_REGIONS = frozenset({"DE", "AT", "BY"})

#: Region used when no preference is set and the market is unknown.
DEFAULT_PRICING_REGION = "DE"

#: Atlas source used when the org has no preferred source set.
DEFAULT_ATLAS_SOURCE = "EXAMPLE"

#: Org market ("de"|"at") -> atlas region; anything unknown falls back DE.
_MARKET_TO_REGION = {"de": "DE", "at": "AT"}


def get_org_market(org_id: str | uuid.UUID, session: Session) -> str:
    """Effective market for one org (``"at"`` default; never raises)."""
    try:
        ouid = uuid.UUID(str(org_id))
    except (ValueError, AttributeError, TypeError):
        return DEFAULT_MARKET
    try:
        market = session.scalar(select(Organization.market).where(Organization.id == ouid))
    except Exception:  # noqa: BLE001 - market must never break a request
        return DEFAULT_MARKET
    return market if market in MARKETS else DEFAULT_MARKET


def get_pricing_region(org_id: str | uuid.UUID, session: Session) -> str:
    """Effective atlas region for one org (never raises).

    Precedence:

    1. ``Organization.default_pricing_region`` when set and one of
       ``DE`` | ``AT`` | ``BY`` (case-normalized uppercase).
    2. Market-derived: ``"de"`` -> ``"DE"``, ``"at"`` -> ``"AT"``,
       unknown -> ``"DE"``.
    """
    try:
        ouid = uuid.UUID(str(org_id))
    except (ValueError, AttributeError, TypeError):
        return DEFAULT_PRICING_REGION
    try:
        row = session.execute(
            select(Organization.default_pricing_region, Organization.market).where(
                Organization.id == ouid
            )
        ).first()
    except Exception:  # noqa: BLE001 - pricing region must never break a request
        return DEFAULT_PRICING_REGION
    if row is None:
        return DEFAULT_PRICING_REGION
    region = (row[0] or "").strip().upper()
    if region in PRICING_REGIONS:
        return region
    return _MARKET_TO_REGION.get((row[1] or "").strip().lower(), DEFAULT_PRICING_REGION)


def get_atlas_source(org_id: str | uuid.UUID, session: Session) -> str:
    """Effective atlas source for one org (``"EXAMPLE"`` default; never raises)."""
    try:
        ouid = uuid.UUID(str(org_id))
    except (ValueError, AttributeError, TypeError):
        return DEFAULT_ATLAS_SOURCE
    try:
        source = session.scalar(
            select(Organization.default_atlas_source).where(Organization.id == ouid)
        )
    except Exception:  # noqa: BLE001 - atlas source must never break a request
        return DEFAULT_ATLAS_SOURCE
    return (source or "").strip() or DEFAULT_ATLAS_SOURCE
