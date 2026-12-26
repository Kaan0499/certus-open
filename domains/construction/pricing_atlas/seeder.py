"""Atlas seeding (Wave 1): reference-table upserts + org vault projection.

- ``seed_reference_table``: idempotent upsert of fixture entries into the
  GLOBAL ``pricing_atlas`` table, matched by ``(atlas_code, source)``.
  Never commits — the caller owns the transaction.
- ``seed_vault_from_atlas``: projects atlas entries into an org's
  ``vault_records`` as LOW-confidence reference estimates (market reference
  prices, not confirmed quotes) linked via ``atlas_id``. Idempotent: a vault
  record with the same ``atlas_id`` for the org is skipped.
- ``valorize_price`` / ``valorize_range``: BpiIndex valorization of
  reference prices to today. A price already at/after the target date is
  returned unchanged — never re-valorize (and never deflate a future price).

JSONB columns have no Decimal type, so ``component_breakdown`` and the
``component_breakdown`` split store floats (the same trade-off the D3
provenance stamps make with the valorization ``factor``).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models.pricing_reference import PricingAtlas
from db.models.vault import VaultRecord
from domains.construction.parser_onlv.extensions.unit_conversion import normalize_unit
from domains.construction.pricing_atlas.loader import AtlasEntry, AtlasLoader
from domains.construction.vault import Valorizer, embed_text

_DEFAULT_VALORIZER = Valorizer()


def _float_or_none(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _resolve_price_and_date(
    entry_or_price: AtlasEntry | Decimal | float | str, price_date: date | None
) -> tuple[Decimal, date]:
    """(price, from_date) from an AtlasEntry (uses its price_mid + date) or a raw price."""
    if isinstance(entry_or_price, AtlasEntry):
        if entry_or_price.price_mid is None:
            raise ValueError(f"atlas {entry_or_price.atlas_code}: no price_mid to valorize")
        from_date = price_date or entry_or_price.price_date
        if from_date is None:
            raise ValueError(f"atlas {entry_or_price.atlas_code}: no price_date")
        return entry_or_price.price_mid, from_date
    if price_date is None:
        raise ValueError("price_date is required when valorizing a raw price")
    return Decimal(str(entry_or_price)), price_date


def valorize_price(
    entry_or_price: AtlasEntry | Decimal | float | str,
    price_date: date | None = None,
    *,
    as_of: date | None = None,
) -> Decimal:
    """BpiIndex-valorize a reference price to ``as_of`` (default today).

    Never re-valorize: a price already at/after the target date is returned
    unchanged (the Valorizer's factor would be a deflation, which a future
    reference price must not silently undergo).
    """
    price, from_date = _resolve_price_and_date(entry_or_price, price_date)
    target = as_of or date.today()
    if from_date >= target:
        return price
    return _DEFAULT_VALORIZER.valorize(price, from_date, target)


def valorize_range(
    entry: AtlasEntry, *, as_of: date | None = None
) -> tuple[Decimal, Decimal, Decimal]:
    """Valorized (low, mid, high); missing bounds fall back to the valorized mid."""
    target = as_of or date.today()
    if entry.price_mid is None:
        raise ValueError(f"atlas {entry.atlas_code}: no price_mid — cannot valorize a range")
    mid = valorize_price(entry, as_of=target)
    low = (
        mid
        if entry.price_low is None
        else valorize_price(entry.price_low, entry.price_date, as_of=target)
    )
    high = (
        mid
        if entry.price_high is None
        else valorize_price(entry.price_high, entry.price_date, as_of=target)
    )
    return low, mid, high


class AtlasSeeder:
    """Idempotent seeding of the global reference table + an org's vault."""

    def seed_reference_table(
        self, session: Session, path: str | Path | None = None
    ) -> tuple[int, int]:
        """Upsert fixture entries into ``pricing_atlas`` by (atlas_code, source).

        Returns ``(inserted, skipped)``; existing rows are skipped, never
        updated (the atlas is curated centrally — a re-seed must not clobber
        curated data). No commit: the caller owns the transaction.
        """
        entries = AtlasLoader().load_fixture(path)
        pairs = {
            (code, source)
            for code, source in session.execute(
                select(PricingAtlas.atlas_code, PricingAtlas.source)
            ).all()
        }
        inserted = skipped = 0
        for entry in entries:
            if (entry.atlas_code, entry.source) in pairs:
                skipped += 1
                continue
            session.add(
                PricingAtlas(
                    atlas_code=entry.atlas_code,
                    position_text=entry.position_text,
                    unit=entry.unit,
                    trade=entry.trade,
                    region=entry.region,
                    time_h=entry.time_h,
                    price_low=entry.price_low,
                    price_mid=entry.price_mid,
                    price_high=entry.price_high,
                    labor_component=entry.labor,
                    material_component=entry.material,
                    equipment_component=entry.equipment,
                    source=entry.source,
                    price_date=entry.price_date,
                    confidence=entry.confidence,
                )
            )
            pairs.add((entry.atlas_code, entry.source))
            inserted += 1
        session.flush()
        return inserted, skipped

    def seed_vault_from_atlas(
        self,
        session: Session,
        org_id: uuid.UUID | str,
        *,
        path: str | Path | None = None,
        limit: int | None = None,
        valorizer: Valorizer | None = None,
    ) -> tuple[int, int]:
        """Project atlas entries into the org's ``vault_records``.

        Each seeded record: description = position text, registry-normalized
        unit, ``price_raw`` = price_mid (valorized to today via the
        Valorizer), low/high range, component split, ``atlas_id`` FK and a
        provenance + quality stamp naming the atlas source. Confidence is
        LOW by construction (``confidence:low`` quality tag): these are
        reference estimates, not confirmed quotes. Skips entries the org
        already has (same ``atlas_id``). Returns ``(seeded, skipped)``.
        """
        org = uuid.UUID(str(org_id))
        entries = AtlasLoader().load_fixture(path)
        if limit is not None:
            entries = entries[:limit]
        if not entries:
            return 0, 0
        self.seed_reference_table(session, path)
        rows = session.execute(
            select(PricingAtlas.id, PricingAtlas.atlas_code).where(
                PricingAtlas.source == entries[0].source
            )
        ).all()
        id_by_code = {code: row_id for row_id, code in rows}
        atlas_ids = [id_by_code[e.atlas_code] for e in entries if e.atlas_code in id_by_code]
        seeded_ids = set(
            session.scalars(
                select(VaultRecord.atlas_id).where(
                    VaultRecord.org_id == org,
                    VaultRecord.atlas_id.in_(atlas_ids),
                )
            ).all()
        )
        valorizer = valorizer or _DEFAULT_VALORIZER
        today = date.today()
        seeded = skipped = 0
        for entry in entries:
            atlas_id = id_by_code.get(entry.atlas_code)
            if atlas_id is None or atlas_id in seeded_ids or entry.price_mid is None:
                skipped += 1
                continue
            out = valorizer.outcome(entry.price_mid, entry.price_date, today, applied_at=today)
            provenance: dict[str, object] = {
                "source": entry.source,
                "doc": f"pricing_atlas:{entry.source}/{entry.atlas_code}",
                "atlas_code": entry.atlas_code,
                "atlas_seed": True,
            }
            if out.stamp is not None:
                provenance["valorization"] = out.stamp.to_dict()
            quality = ["atlas-seeded", "confidence:low", out.tag]
            if out.stale_flag:
                quality.append(out.stale_flag)
            session.add(
                VaultRecord(
                    org_id=org,
                    position_text=entry.position_text,
                    unit=normalize_unit(entry.unit) or entry.unit,
                    price_raw=entry.price_mid,
                    price_valorized=out.price,
                    date=entry.price_date,
                    provenance=provenance,
                    quality=quality,
                    embedding=embed_text(entry.position_text),
                    atlas_id=atlas_id,
                    price_range_low=entry.price_low,
                    price_range_high=entry.price_high,
                    component_breakdown={
                        "labor": _float_or_none(entry.labor),
                        "material": _float_or_none(entry.material),
                        "equipment": _float_or_none(entry.equipment),
                    },
                )
            )
            seeded_ids.add(atlas_id)
            seeded += 1
        session.flush()
        return seeded, skipped


__all__ = ["AtlasSeeder", "valorize_price", "valorize_range"]
