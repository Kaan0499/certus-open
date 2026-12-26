"""Seed the fixture rules into the GLOBAL kalkulation_rules table.

Upsert-by-skip: a rule already present for (rule_type, component, source) is
left untouched, so re-running is idempotent. The caller commits — the seeder
only adds rows to the session.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models.pricing_reference import KalkulationRule

from .rules import load_fixture


def seed_reference_table(session: Session) -> tuple[int, int]:
    """Upsert the fixture rules; returns (inserted, skipped)."""
    bundle = load_fixture()
    existing = session.execute(
        select(KalkulationRule.rule_type, KalkulationRule.component).where(
            KalkulationRule.source == bundle.source
        )
    ).all()
    existing_keys = {(rule_type, component) for rule_type, component in existing}

    inserted = 0
    skipped = 0
    for row in bundle.rule_rows:
        if (row.rule_type, row.component) in existing_keys:
            skipped += 1
            continue
        session.add(
            KalkulationRule(
                rule_type=row.rule_type,
                component=row.component,
                base=row.base,
                rate=row.rate,
                percentage=row.percentage,
                unit=row.unit,
                description=bundle.source_label or None,
                source=bundle.source,
            )
        )
        inserted += 1
    # Flush so a second seed in the SAME uncommitted transaction sees its own
    # pending adds (repo sessions run with autoflush=False).
    session.flush()
    return inserted, skipped
