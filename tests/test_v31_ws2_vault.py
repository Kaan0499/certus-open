"""WS-2 tests: ingestion governance + vault (ARCHITECTURE_v3.1 D3/D4).

Covers the D3 pipeline gates (dedupe, unit-normalize, BPI valorization,
provenance, quality flags), the tenant-scoped vault table and the D4
feedback write-back (provenance=user-confirmed).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from db.models.enums import VaultFeedbackAction
from db.models.vault import VaultFeedback, VaultRecord
from domains.construction.parser_onlv.extensions.unit_conversion import (
    convert_price,
    convertible,
    normalize_unit,
)
from domains.construction.vault import (
    PositionInput,
    Provenance,
    Valorizer,
    VaultRepository,
    cosine,
    embed_text,
    ingest_positions,
)

_EMBED_DIM = 384


def _inp(
    text: str,
    *,
    code: str | None = "00.01.01.P1",
    unit: str = "t",
    price: str = "80",
    day: tuple[int, int, int] = (2025, 1, 15),
    provenance: Provenance | None = None,
    supplier: str | None = "Abbruch AG",
) -> PositionInput:
    return PositionInput(
        position_text=text,
        gaeb_code=code,
        unit=unit,
        price_raw=price,
        date=date(*day),
        provenance=provenance or Provenance(source="own_lv", doc="lv-2025.xlsx", page=3, line=12),
        supplier=supplier,
    )


def test_unit_normalization_and_price_conversion() -> None:
    """Alias spellings map to canonical units; t->kg price divides by 1000."""
    assert normalize_unit("m3") == "m³"
    assert normalize_unit("QM") == "m²"
    assert normalize_unit("to") == "t"
    assert normalize_unit("Sackmetern") is None  # unknown stays unknown
    assert convertible("t", "kg") is True
    assert convertible("t", "m³") is False
    assert convert_price("100", "t", "kg") == Decimal("0.1")
    assert convert_price("100", "to", "t") == Decimal(100)


def test_ingest_persists_record_with_embedding_and_provenance(db_session, bootstrap_org) -> None:
    """D3: parse->...->embed->vault; provenance + 384-dim embedding stored."""
    inp = _inp("Bauschutt BM-1 abfahren und entsorgen", price="80")
    report = ingest_positions(db_session, bootstrap_org, [inp])
    assert report.ingested == 1
    record = db_session.query(VaultRecord).one()
    assert record.embedding is not None
    assert len(record.embedding) == _EMBED_DIM
    assert record.provenance["source"] == "own_lv"
    assert record.provenance["page"] == 3
    assert record.unit == "t"
    assert record.price_valorized is not None


def test_ingest_exact_duplicate_skipped(db_session, bootstrap_org) -> None:
    """Identical (code, text, unit) batches dedupe to one record."""
    inp = _inp("Container Bauschutt 7m³ stellen, leeren und abfahren", price="250")
    twin = PositionInput(
        position_text=inp.position_text,
        gaeb_code=inp.gaeb_code,
        unit=inp.unit,
        price_raw=inp.price_raw,
        date=inp.date,
        provenance=inp.provenance,
        supplier=inp.supplier,
    )
    report = ingest_positions(db_session, bootstrap_org, [inp, twin])
    assert report.ingested == 1
    assert report.duplicates_skipped == 1


def test_ingest_fuzzy_near_duplicate_kept_and_flagged(db_session, bootstrap_org) -> None:
    """Near-identical text with a DIFFERENT price is kept AND flagged —
    uncertain matches are never silently dropped (dedup philosophy)."""
    first = _inp("Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", price="80")
    second = _inp("Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren.", price="90")
    report = ingest_positions(db_session, bootstrap_org, [first, second])
    assert report.ingested == 2
    assert report.duplicates_skipped == 0
    flat = [f for flags in report.quality_flags for f in flags]
    assert "possible_duplicate" in flat


def test_ingest_quality_flags(db_session, bootstrap_org) -> None:
    """Missing GAEB code + unknown unit + batch price outliers flag."""
    inputs = [
        _inp("Bauschutt BM-1 abfahren", price="80"),
        _inp("Mysterioese Pauschale ohne Code", code=None, unit="Sackmeter", price="5000"),
        _inp("Bodenaushub BM-3 verladen", price="0.5"),
    ]
    report = ingest_positions(db_session, bootstrap_org, inputs)
    assert report.flagged >= 2
    flat = [f for flags in report.quality_flags for f in flags]
    assert "missing_gaeb_code" in flat
    assert "unit_unknown" in flat
    assert "price_outlier" in flat


def test_valorization_bpi_real_factor(db_session, bootstrap_org) -> None:
    """Default index = BpiIndex OFFICIAL table: valorized = raw * quarter ratio.

    2024-06-01 -> 2024Q2 (122.9); today -> holds at 2026Q2 (130.2):
    factor = 130.2 / 122.9 = 1.0593979...; 80 * factor = 84.7518.
    """
    inp = _inp("Bauschutt BM-1 abfahren", price="80", day=(2024, 6, 1))
    ingest_positions(db_session, bootstrap_org, [inp])
    record = db_session.query(VaultRecord).one()
    assert record.price_raw == Decimal(80)
    assert record.price_valorized == Decimal("84.7518")
    assert "valorized:bpi-2026q2" in (record.quality or [])
    assert "valorized:stub" not in (record.quality or [])


def test_valorization_with_injected_index(db_session, bootstrap_org) -> None:
    """An injected index source scales the valorized price (hook works)."""

    class FixedIndex:
        def factor(self, from_date: date, to_date: date) -> float:
            return 1.1

    inp = _inp("Bauschutt BM-1 abfahren (index)", price="100", day=(2024, 6, 1))
    ingest_positions(db_session, bootstrap_org, [inp], valorizer=Valorizer(FixedIndex()))
    record = db_session.query(VaultRecord).one()
    assert record.price_valorized == Decimal(110).quantize(Decimal("0.0001"))


def test_tenant_isolation(db_session, bootstrap_org) -> None:
    """Org B can neither read nor write back onto org A's vault rows."""
    inp = _inp("Geheime Kalkulationsposition", price="99")
    ingest_positions(db_session, bootstrap_org, [inp])
    record = db_session.query(VaultRecord).one()
    other_repo: Any = VaultRepository(db_session, "33333333-3333-3333-3333-333333333333")
    assert other_repo.get(record.id) is None
    assert other_repo.candidates() == []
    with pytest.raises(ValueError):
        other_repo.write_back(record.id, VaultFeedbackAction.CORRECTED, "10")


def test_feedback_write_back_user_confirmed(db_session, bootstrap_org) -> None:
    """D4: corrected price write-back carries provenance=user-confirmed."""
    inp = _inp("Bauschutt BM-1 abfahren", price="80")
    ingest_positions(db_session, bootstrap_org, [inp])
    record = db_session.query(VaultRecord).one()
    repo = VaultRepository(db_session, bootstrap_org)
    feedback = repo.write_back(
        record.id, VaultFeedbackAction.CORRECTED, "95", note="Preis korrigiert"
    )
    assert isinstance(feedback, VaultFeedback)
    assert feedback.provenance == "user-confirmed"
    assert feedback.action == "corrected"
    assert feedback.price_after == Decimal(95)
    db_session.refresh(record)
    # corrected 95 re-valorized from 2025-01-15 (2025Q1 = 123.5) to today
    # (holds 2026Q2 = 130.2): 95 * 130.2/123.5 = 100.1538
    assert record.price_valorized == Decimal("100.1538")
    assert "user-confirmed" in record.quality


def test_feedback_accept(db_session, bootstrap_org) -> None:
    """Accepted feedback stores the confirmed price as-is."""
    inp = _inp("Bauschutt BM-1 abfahren", price="80")
    ingest_positions(db_session, bootstrap_org, [inp])
    record = db_session.query(VaultRecord).one()
    repo = VaultRepository(db_session, bootstrap_org)
    feedback = repo.write_back(record.id, "accepted", record.price_raw)
    assert feedback.action == "accepted"
    assert feedback.price_after == Decimal(80)


def test_accepted_feedback_count_counts_accepts_only(db_session, bootstrap_org) -> None:
    """D8 confirm-count source: only ACCEPTED feedback rows count.

    Adversarial fix 2-A: a double-confirm must NOT inflate the count - the
    repository returns the existing feedback row idempotently (one row per
    (record, action), DB-enforced), so a double-click moves the count by
    exactly one.
    """
    inp = _inp("Bauschutt BM-1 abfahren", price="80")
    ingest_positions(db_session, bootstrap_org, [inp])
    record = db_session.query(VaultRecord).one()
    repo = VaultRepository(db_session, bootstrap_org)
    assert repo.accepted_feedback_count() == 0
    repo.write_back(record.id, VaultFeedbackAction.ACCEPTED, "80")
    repo.write_back(record.id, VaultFeedbackAction.ACCEPTED, "80")  # double-submit
    repo.write_back(record.id, VaultFeedbackAction.CORRECTED, "95")
    assert repo.accepted_feedback_count() == 1
    other = VaultRepository(db_session, "44444444-4444-4444-4444-444444444444")
    assert other.accepted_feedback_count() == 0


def test_embedding_deterministic_cosine() -> None:
    """Same text -> sim ~1.0; unrelated text -> clearly lower; 384 dims."""
    a = embed_text("Bauschutt BM-1 abfahren und entsorgen")
    b = embed_text("Bauschutt BM-1 abfahren und entsorgen")
    c = embed_text("Lieferung von Betonwaenden inklusive Versatz")
    assert len(a) == 384
    assert cosine(a, b) > 0.999
    assert cosine(a, c) < 0.5
