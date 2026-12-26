"""Atlas loader (Wave 1): fixture JSON / ``pricing_atlas`` rows -> AtlasEntry.

The fixture is the committed example seed (``datasets/pricing_reference/``):
freely invented data. Users with a licensed price reference can load their own
file in the same JSON schema via ``load_fixture(path)``. Validation is fail-loud on structure (missing
code/text/unit, malformed or non-positive prices -> ``ValueError`` naming the
file and entry) and warn-only on plausibility (``price_mid`` outside
``[price_low, price_high]``, missing ``price_mid``) — a weird reference range
is worth surfacing, not aborting a seed run over.
"""

from __future__ import annotations

import json
import warnings
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models.pricing_reference import PricingAtlas

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FIXTURE = REPO_ROOT / "datasets" / "pricing_reference" / "example_site_setup_items.json"

#: Numeric price fields validated positive (None = not stated).
_PRICE_FIELDS = ("price_low", "price_mid", "price_high", "labor", "material", "equipment")


@dataclass(frozen=True)
class AtlasEntry:
    """One atlas position (in-memory shape of a PricingAtlas row)."""

    atlas_code: str
    position_text: str
    unit: str
    trade: str | None
    region: str
    time_h: Decimal | None
    price_low: Decimal | None
    price_mid: Decimal | None
    price_high: Decimal | None
    labor: Decimal | None
    material: Decimal | None
    equipment: Decimal | None
    source: str
    price_date: date
    confidence: str


def _decimal(value: object, field: str, origin: str, idx: int) -> Decimal:
    """Coerce a JSON scalar to Decimal, fail loud on garbage/non-positive."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        # Wave-1 spec: structural fixture errors are ValueErrors (fail-loud, clear
        # message) — not TypeErrors; noqa keeps that contract against TRY004.
        raise ValueError(  # noqa: TRY004
            f"{origin}: entry {idx}: {field} is not a number: {value!r}"
        )
    try:
        number = Decimal(str(value).strip().replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError(f"{origin}: entry {idx}: {field} is not a number: {value!r}") from exc
    if number <= 0:
        raise ValueError(f"{origin}: entry {idx}: {field} must be > 0, got {number}")
    return number


def _required_text(raw: dict[str, object], key: str, origin: str, idx: int) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{origin}: entry {idx}: {key} missing or empty")
    return value.strip()


def _parse_date(value: object, origin: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(f"{origin}: bad ISO date {value!r}") from exc


def _build_entry(
    raw: object, defaults: dict[str, object], origin: str, idx: int
) -> tuple[AtlasEntry, list[str]]:
    """Validate + map one fixture entry; return the entry and its warnings."""
    warnings_here: list[str] = []
    if not isinstance(raw, dict):
        # Wave-1 spec: structural fixture errors are ValueErrors (not TypeErrors).
        raise ValueError(  # noqa: TRY004
            f"{origin}: entry {idx}: expected an object, got {type(raw).__name__}"
        )
    atlas_code = _required_text(raw, "atlas_code", origin, idx)
    position_text = _required_text(raw, "position_text", origin, idx)
    unit = _required_text(raw, "unit", origin, idx)
    price_date = _parse_date(raw.get("price_date") or defaults["price_date"], origin)
    prices: dict[str, Decimal | None] = {
        field: (None if raw.get(field) is None else _decimal(raw[field], field, origin, idx))
        for field in _PRICE_FIELDS
    }
    low, mid, high = prices["price_low"], prices["price_mid"], prices["price_high"]
    if mid is None:
        warnings_here.append(f"{origin}: entry {idx} ({atlas_code}): no price_mid — not priceable")
    elif low is not None and high is not None and not low <= mid <= high:
        warnings_here.append(
            f"{origin}: entry {idx} ({atlas_code}): price_mid {mid} outside [{low}, {high}]"
        )
    time_raw = raw.get("time_h")
    entry = AtlasEntry(
        atlas_code=atlas_code,
        position_text=position_text,
        unit=unit,
        trade=str(raw.get("trade") or defaults["trade"]) or None,
        region=str(raw.get("region") or defaults["region"]),
        time_h=None if time_raw is None else _decimal(time_raw, "time_h", origin, idx),
        price_low=low,
        price_mid=mid,
        price_high=high,
        labor=prices["labor"],
        material=prices["material"],
        equipment=prices["equipment"],
        source=str(raw.get("source") or defaults["source"]),
        price_date=price_date,
        confidence=str(raw.get("confidence") or defaults["confidence"]),
    )
    return entry, warnings_here


class AtlasLoader:
    """Load atlas entries from the packaged fixture or the ``pricing_atlas`` table."""

    def load_fixture(self, path: str | Path | None = None) -> list[AtlasEntry]:
        """Read + validate a fixture JSON (default: the example items)."""
        fixture = DEFAULT_FIXTURE if path is None else Path(path)
        origin = str(fixture)
        try:
            data = json.loads(fixture.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{origin}: not valid JSON ({exc})") from exc
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            raise ValueError(  # noqa: TRY004 - spec: structural errors are ValueErrors
                f"{origin}: expected an object with an 'entries' list"
            )
        defaults: dict[str, object] = {
            "source": data.get("source"),
            "region": data.get("region", "DE"),
            "trade": data.get("trade"),
            "price_date": data.get("price_date"),
            "confidence": data.get("confidence", "MEDIUM"),
        }
        if not defaults["source"]:
            raise ValueError(f"{origin}: top-level 'source' missing")
        if not defaults["price_date"]:
            raise ValueError(f"{origin}: top-level 'price_date' missing")
        entries: list[AtlasEntry] = []
        for idx, raw in enumerate(data["entries"]):
            entry, entry_warnings = _build_entry(raw, defaults, origin, idx)
            for warning in entry_warnings:
                warnings.warn(warning, UserWarning, stacklevel=2)
            entries.append(entry)
        return entries

    def load_from_db(
        self, session: Session, *, region: str | None = None, source: str | None = None
    ) -> list[AtlasEntry]:
        """Read atlas entries from the global ``pricing_atlas`` table."""
        stmt = select(PricingAtlas)
        if region is not None:
            stmt = stmt.where(PricingAtlas.region == region)
        if source is not None:
            stmt = stmt.where(PricingAtlas.source == source)
        stmt = stmt.order_by(PricingAtlas.atlas_code)
        return [
            AtlasEntry(
                atlas_code=row.atlas_code,
                position_text=row.position_text,
                unit=row.unit,
                trade=row.trade,
                region=row.region,
                time_h=row.time_h,
                price_low=row.price_low,
                price_mid=row.price_mid,
                price_high=row.price_high,
                labor=row.labor_component,
                material=row.material_component,
                equipment=row.equipment_component,
                source=row.source,
                price_date=row.price_date,
                confidence=row.confidence,
            )
            for row in session.scalars(stmt).all()
        ]


__all__ = ["DEFAULT_FIXTURE", "REPO_ROOT", "AtlasEntry", "AtlasLoader"]
