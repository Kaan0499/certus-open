"""Vault repository (ARCHITECTURE_v3.1 D4, WS-2).

Org-scoped access to the vault + the D4 feedback write-back: accepted or
corrected prices are written back with ``provenance=user-confirmed`` — the
human confirmation trail (P2). A correction becomes the record's effective
price (``price_valorized`` re-valorized from the corrected price) and the
record is quality-tagged ``user-confirmed``.

Atlas seeding (plan §5.4/§7.4): ``seed_from_atlas`` projects the GLOBAL
pricing-atlas reference entries into an org's vault as LOW-confidence
reference estimates (market reference prices, never confirmed quotes) —
idempotent per org via the ingestion normalized-text key, per-entry errors
collected instead of raised (report-not-fail), one commit at the end.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db.models.enums import VaultFeedbackAction
from db.models.pricing_reference import PricingAtlas
from db.models.vault import VaultFeedback, VaultRecord
from domains.construction.parser_onlv.extensions.unit_conversion import normalize_unit
from domains.construction.vault.embedding import embed_text
from domains.construction.vault.ingestion import Valorizer, _normalized_text_key

#: The only packaged atlas source (plan §5.4): the invented example items.
ATLAS_SOURCE_EXAMPLE = "EXAMPLE"


def _float_or_none(value: Decimal | None) -> float | None:
    """JSONB has no Decimal type — components travel as floats (seeder convention)."""
    return None if value is None else float(value)


@dataclass
class SeedReport:
    """Outcome of one ``seed_from_atlas`` run (plan §5.4).

    ``errors`` carries one message per failed entry (atlas_code + reason) —
    a bad entry never aborts the batch and never surfaces as a 500.
    """

    seeded: int = 0
    skipped_existing: int = 0
    errors: list[str] = field(default_factory=list)


class VaultRepository:
    """Org-scoped vault queries + D4 feedback write-back."""

    def __init__(
        self, session: Session, org_id: uuid.UUID | str, *, valorizer: Valorizer | None = None
    ) -> None:
        self.session = session
        self.org_id = uuid.UUID(str(org_id))
        self.valorizer = valorizer or Valorizer()

    def add(self, record: VaultRecord) -> VaultRecord:
        record.org_id = self.org_id
        self.session.add(record)
        self.session.flush()
        return record

    def get(self, record_id: uuid.UUID | str) -> VaultRecord | None:
        """Fetch one record — always within THIS org (tenant boundary)."""
        stmt = select(VaultRecord).where(
            VaultRecord.id == uuid.UUID(str(record_id)),
            VaultRecord.org_id == self.org_id,
        )
        return self.session.scalars(stmt).one_or_none()

    def candidates(self, *, limit: int = 100, gaeb_prefix: str | None = None) -> list[VaultRecord]:
        """Candidate rows for retrieval (org-scoped, newest first)."""
        stmt = select(VaultRecord).where(VaultRecord.org_id == self.org_id)
        if gaeb_prefix:
            stmt = stmt.where(VaultRecord.gaeb_code.like(f"{gaeb_prefix}%"))
        stmt = stmt.order_by(VaultRecord.date.desc()).limit(limit)
        return list(self.session.scalars(stmt).all())

    def accepted_feedback_count(self) -> int:
        """COUNT of this org's accepted feedback rows (D8 confirm-count)."""
        stmt = (
            select(func.count())
            .select_from(VaultFeedback)
            .where(
                VaultFeedback.org_id == self.org_id,
                VaultFeedback.action == VaultFeedbackAction.ACCEPTED.value,
            )
        )
        return int(self.session.scalar(stmt) or 0)

    def write_back(
        self,
        record_id: uuid.UUID | str,
        action: VaultFeedbackAction | str,
        price_after: Decimal | float | str,
        *,
        note: str | None = None,
    ) -> VaultFeedback:
        """D4 feedback write-back with provenance=user-confirmed (P2).

        - ``accepted``: the suggested price was confirmed as-is.
        - ``corrected``: the human set a new price (price_before != after).
        The record's effective price (``price_valorized``) is re-valorized
        from the confirmed price; the raw price stays untouched (history in
        provenance + feedback rows).
        """
        record = self.get(record_id)
        if record is None:
            raise ValueError(f"vault record {record_id} not found in org {self.org_id}")
        action = action.value if isinstance(action, VaultFeedbackAction) else str(action)
        if action not in {VaultFeedbackAction.ACCEPTED.value, VaultFeedbackAction.CORRECTED.value}:
            raise ValueError(f"invalid feedback action: {action!r}")
        after = Decimal(str(price_after))
        # Idempotency (2-A): one feedback row per (record, action). A
        # double-submit (double-click, retried request, concurrent confirm)
        # must NOT inflate accepted_feedback_count() - the D8 router uses
        # that count to gate the mandatory-confirm safety net.
        existing = self.session.scalars(
            select(VaultFeedback).where(
                VaultFeedback.org_id == self.org_id,
                VaultFeedback.vault_record_id == record.id,
                VaultFeedback.action == action,
            )
        ).first()
        if existing is not None:
            # Re-confirm/correct of the same record: update the price in
            # place (the human may refine it) but never add a second row.
            before = (
                record.price_valorized if record.price_valorized is not None else record.price_raw
            )
            existing.price_before = before
            existing.price_after = after
            if note is not None:
                existing.note = note
            self._revalorize(record, after)
            self.session.flush()
            return existing
        before = record.price_valorized if record.price_valorized is not None else record.price_raw
        feedback = VaultFeedback(
            org_id=self.org_id,
            vault_record_id=record.id,
            action=action,
            price_before=before,
            price_after=after,
            provenance="user-confirmed",
            note=note,
        )
        self.session.add(feedback)
        self._revalorize(record, after)
        try:
            self.session.flush()
        except IntegrityError:
            # Lost the race: a concurrent confirm of the same (record,
            # action) committed first and the unique constraint fired. The
            # pre-check above cannot see an uncommitted peer row. Re-route
            # through the idempotent update path on a fresh read - the
            # caller must see 200 + the ONE feedback row, never a 500.
            self.session.rollback()
            # rollback also discarded the request's transaction-local
            # app.tenant_id GUC - without it RLS hides every row and the
            # re-select below would see nothing. Re-arm the tenant first.
            from sqlalchemy import text as _text

            self.session.execute(
                _text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": str(self.org_id)},
            )
            record = self.get(record_id)
            if record is None:  # pragma: no cover - same txn just wrote it
                raise
            existing = self.session.scalars(
                select(VaultFeedback).where(
                    VaultFeedback.org_id == self.org_id,
                    VaultFeedback.vault_record_id == record.id,
                    VaultFeedback.action == action,
                )
            ).first()
            if existing is None:  # pragma: no cover - constraint says otherwise
                raise
            before = (
                record.price_valorized if record.price_valorized is not None else record.price_raw
            )
            existing.price_before = before
            existing.price_after = after
            if note is not None:
                existing.note = note
            self._revalorize(record, after)
            self.session.flush()
            return existing
        return feedback

    def _revalorize(self, record: VaultRecord, after: Decimal) -> None:
        """Refresh the effective (valorized) price + provenance on write-back.

        Uses the engine's current index source and replaces any previous
        ``valorized:*`` / ``index_stale:*`` quality flag, so the record always
        carries exactly one honest valorization tag (plus the staleness
        warning when the table lags) alongside ``user-confirmed``. The
        structured adjustment provenance (``provenance["valorization"]``:
        index_series, base_period, quarter, factor, applied_at) is re-stamped
        from the current table — or dropped when the source cannot stamp.
        """
        today = date.today()
        if hasattr(self.valorizer, "outcome"):
            out = self.valorizer.outcome(after, record.date, today, applied_at=today)
            price, tag, stamp, stale = out.price, out.tag, out.stamp, out.stale_flag
        else:  # pragma: no cover - injected test doubles with a bare valorize()
            price = self.valorizer.valorize(after, record.date)
            tag, stamp, stale = "valorized:custom", None, None
        record.price_valorized = price
        provenance = dict(record.provenance or {})
        if stamp is not None:
            provenance["valorization"] = stamp.to_dict()
        else:
            provenance.pop("valorization", None)
        record.provenance = provenance
        quality = {
            q
            for q in (record.quality or [])
            if not str(q).startswith(("valorized:", "index_stale:"))
        }
        quality.add(tag)
        if stale:
            quality.add(stale)
        quality.add("user-confirmed")
        record.quality = sorted(quality)

    def seed_from_atlas(
        self,
        *,
        atlas_source: str = ATLAS_SOURCE_EXAMPLE,
        trade: str | None = None,
        region: str | None = None,
    ) -> SeedReport:
        """Seed this org's vault from the global pricing atlas (plan §5.4/§7.4).

        For each fixture entry of ``atlas_source`` (only the packaged
        ``EXAMPLE`` fixture exists; anything else raises ``ValueError``,
        which the API maps to 422) an org-scoped LOW-confidence VaultRecord is
        created: ``price_raw`` = the atlas mid, the fixture range + component
        split, ``atlas_id`` = the global ``pricing_atlas`` row (looked up by
        atlas_code + region) and provenance ``atlas:<source>`` with no source
        document. Optional ``trade`` / ``region`` filters narrow the entries
        (region case-insensitive). Idempotent per org: an entry whose
        normalized position text the org already owns is skipped. A single bad
        entry lands in the report's ``errors`` (savepoint rollback, never a
        raised error); ONE commit runs at the end. Callers must not rely on
        the request's tenant GUC surviving that commit (transaction-local).
        """
        if atlas_source != ATLAS_SOURCE_EXAMPLE:
            raise ValueError(
                f"unsupported atlas source: {atlas_source!r} "
                f"(only {ATLAS_SOURCE_EXAMPLE!r} is packaged)"
            )
        # Lazy import: pricing_atlas.seeder imports the vault package, so a
        # module-level import here would cycle through vault.__init__.
        from domains.construction.pricing_atlas.loader import AtlasLoader
        from domains.construction.pricing_atlas.seeder import AtlasSeeder

        region_filter = region.strip().upper() if region and region.strip() else None
        entries = AtlasLoader().load_fixture()
        if trade is not None:
            entries = [e for e in entries if e.trade == trade]
        if region_filter is not None:
            entries = [e for e in entries if e.region.upper() == region_filter]

        # The GLOBAL reference rows must exist before the org projection can
        # link atlas_id — idempotent upsert (inserted rows are skipped).
        AtlasSeeder().seed_reference_table(self.session)
        atlas_ids: dict[tuple[str, str], uuid.UUID] = {
            (code, atlas_region): row_id
            for row_id, code, atlas_region in self.session.execute(
                select(PricingAtlas.id, PricingAtlas.atlas_code, PricingAtlas.region).where(
                    PricingAtlas.source == atlas_source
                )
            ).all()
        }
        existing_keys: set[str] = {
            _normalized_text_key(t)
            for t in self.session.scalars(
                select(VaultRecord.position_text).where(VaultRecord.org_id == self.org_id)
            ).all()
        }

        report = SeedReport()
        for entry in entries:
            text_key = _normalized_text_key(entry.position_text)
            if text_key in existing_keys:
                report.skipped_existing += 1
                continue
            price_mid = entry.price_mid
            if price_mid is None:
                report.errors.append(f"{entry.atlas_code}: no price_mid — not priceable")
                continue
            atlas_id = atlas_ids.get((entry.atlas_code, entry.region.upper()))
            if atlas_id is None:
                report.errors.append(
                    f"{entry.atlas_code}: no pricing_atlas row "
                    f"(source={atlas_source}, region={entry.region})"
                )
                continue
            try:
                # Savepoint per entry: a DB-level failure rolls back ONLY this
                # record and stays in the report — the batch is never 500'd.
                with self.session.begin_nested():
                    self.session.add(
                        VaultRecord(
                            org_id=self.org_id,
                            position_text=entry.position_text,
                            unit=normalize_unit(entry.unit) or entry.unit,
                            price_raw=price_mid,
                            date=entry.price_date,
                            provenance={
                                "source": f"atlas:{atlas_source}",
                                "doc": None,
                                "atlas_code": entry.atlas_code,
                                "atlas_seed": True,
                            },
                            quality=["atlas-seeded", "confidence:low"],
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
            except Exception as exc:  # noqa: BLE001 - report-not-fail per entry
                report.errors.append(f"{entry.atlas_code}: {exc}")
            else:
                existing_keys.add(text_key)
                report.seeded += 1
        self.session.commit()
        return report


__all__ = ["ATLAS_SOURCE_EXAMPLE", "SeedReport", "VaultRepository"]
