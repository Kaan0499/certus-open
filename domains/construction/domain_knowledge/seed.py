"""Curated seed for the Domain-Knowledge-Agent (ARCHITECTURE_v3.1 D2).

Corpus-driven since the research ingestion (DOMAIN_KNOWLEDGE_BASE.md v1.0,
committed at ``data/domain_knowledge.yaml``): the full EBV class set
(BM-0/BM-0*/BM-F1..F3 + RC-1..3), the pre-EBV LAGA M20 Z-Klassen and TR
Boden (obsolete 2023-08-01), AltholzV A I–IV + PCB as a SEPARATE category,
DepV DK 0–III, and the OEBRV Z-classes kept from the minimal seed.

The KB RESOLVED the former open calibration: EBV effective_from = 2023-08-01
([HIGH], EBV Art. 1 Mantelverordnung). Tests stay written against the
constants here so they remain consistent.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from db.models.domain_knowledge import Regulation, RegulationClass
from domains.construction.domain_knowledge.corpus import (
    ClassRow,
    Corpus,
    load_corpus,
)

#: Resolved by the research corpus (was OPEN in the minimal seed).
EBV_EFFECTIVE_FROM = date(2023, 8, 1)

#: Arbitrary pre-EBV validity start (the Z classes were in force before EBV).
Z_CLASSES_EFFECTIVE_FROM = date(2000, 1, 1)

SYSTEM_EBV = "EBV"
SYSTEM_OEBRV = "OEBRV"

CORPUS: Corpus = load_corpus()

EBV_REGULATION = {
    "system": SYSTEM_EBV,
    "ref": "EBV-2023",
    "effective_from": EBV_EFFECTIVE_FROM,
}

#: The full curated class corpus (all systems, incl. obsolete pre-EBV rows).
SEED_CLASSES: list[ClassRow] = list(CORPUS.classes)


def seed(session: Session, *, corpus: Corpus | None = None) -> None:
    """Persist the curated corpus into the global tables (idempotent upsert).

    Upserts by natural key (system, ref / system, code): re-running seeds or
    reseeding onto a fresh tenant DB never duplicates rows, and rows that
    already exist are REFRESHED to the corpus values (label, validity
    windows, market tag) so a stale DB converges to the committed corpus.
    """
    corpus = corpus or CORPUS

    existing_regs = {(r.system, r.ref): r for r in session.query(Regulation).all()}
    for reg_row in corpus.regulations:
        existing_reg = existing_regs.get((reg_row.system, reg_row.ref))
        if existing_reg is None:
            session.add(
                Regulation(
                    system=reg_row.system,
                    ref=reg_row.ref,
                    effective_from=reg_row.effective_from,
                    market=reg_row.market,
                )
            )
        else:
            existing_reg.effective_from = reg_row.effective_from
            existing_reg.market = reg_row.market

    existing_classes = {(c.system, c.code): c for c in session.query(RegulationClass).all()}
    for class_row in corpus.classes:
        existing_class = existing_classes.get((class_row.system, class_row.code))
        if existing_class is None:
            session.add(
                RegulationClass(
                    system=class_row.system,
                    code=class_row.code,
                    label=class_row.label,
                    effective_from=class_row.effective_from,
                    obsolete_from=class_row.obsolete_from,
                    market=class_row.market,
                )
            )
        else:
            existing_class.label = class_row.label
            existing_class.effective_from = class_row.effective_from
            existing_class.obsolete_from = class_row.obsolete_from
            existing_class.market = class_row.market
    session.flush()


__all__ = [
    "CORPUS",
    "EBV_EFFECTIVE_FROM",
    "EBV_REGULATION",
    "SEED_CLASSES",
    "SYSTEM_EBV",
    "SYSTEM_OEBRV",
    "Z_CLASSES_EFFECTIVE_FROM",
    "ClassRow",
    "seed",
]
