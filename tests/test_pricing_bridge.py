"""Vault bridge tests: user-confirmed vault prices -> PricedLV (HISTORICAL).

Covers the pure matcher (``vault_fills``: confirmed-only, unit equality after
mapping, code-then-text matching, one record per position) and the pipeline
application step (``Pipeline.apply_vault_fills``: RECONCILED-only,
unpriced-only, unit check, unpriced_ids bookkeeping, DECISION ledger entry,
R1 impact of a filled position).
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.orchestration import Pipeline, PipelineStage, ReplyInput
from db.models.vault import VaultRecord
from domains.construction.parser_onlv import parse_onlv
from domains.construction.pricing_agent.bridge import (
    TEXT_MATCH_THRESHOLD,
    map_vault_unit,
    vault_fills,
)
from spec.contracts.ledger import Event, read_entries
from spec.contracts.priced import PricedPosition, PriceOrigin
from tests.test_t10_orchestrator import (
    ONLV,
    PDF_SRC,
    REPLY_TEXT,
    TEMPLATE_LINES,
    _proposal,
    build_suppliers,
    make_pipeline,
)

ROOT = Path(__file__).resolve().parent.parent
TENDER_DATE = date(2026, 6, 1)

BETON = "01.01.07.03.01"  # Stahlbeton C25/30 liefern und einbauen, m3
PFLASTER = "Z02.01.13.01.02"  # Spezialpflaster Naturstein, m2 (ZPos=1)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tender():
    return parse_onlv(ONLV, source_document_id="doc_onlv_001").tender


def _vault_record(
    position_text: str,
    *,
    unit: str = "m3",
    gaeb_code: str | None = BETON,
    price_raw: str = "180.00",
    price_valorized: str | None = "185.42",
    quality: list[str] | None = None,
    provenance: dict | None = None,
) -> VaultRecord:
    """An unattached VaultRecord (no DB needed for the pure matcher)."""
    return VaultRecord(
        position_text=position_text,
        gaeb_code=gaeb_code,
        unit=unit,
        price_raw=Decimal(price_raw),
        price_valorized=Decimal(price_valorized) if price_valorized is not None else None,
        date=date(2025, 3, 10),
        provenance=provenance or {"doc": "lv-2024.xlsx", "page": 3, "line": 12, "source": "own_lv"},
        quality=list(quality if quality is not None else ["user-confirmed"]),
    )


def _beton_only_model_call(system: str, user: str) -> str:
    """Like prompt_driven_model_call, but answers ONLY the Beton position -
    every other position stays unpriced after reconcile (the vault bridge's
    working surface)."""
    token = re.search(r"token: (\S+)", user).group(1)
    lines = [line for line in TEMPLATE_LINES if line["position_number"].lstrip("Z") == BETON]
    return json.dumps(_proposal(token, PDF_SRC, "pdf", lines=lines), ensure_ascii=False)


def _run_partial_to_reconciled(tmp_path: Path) -> Pipeline:
    """Drive the pipeline to RECONCILED with deliberately partial replies:
    only BETON is priced; PFLASTER and the rest land in unpriced_ids."""
    pipe = make_pipeline(tmp_path, model_call=_beton_only_model_call)
    pipe.ingest(ONLV, source_document_id="doc_onlv_001")
    pipe.package()
    suppliers = build_suppliers(pipe)
    pipe.match(suppliers)
    pipe.dispatch(suppliers)
    pipe.ingest_replies(
        [ReplyInput(request_id=r.request_id, text_export=REPLY_TEXT) for r in pipe.requests]
    )
    pipe.reconcile()
    return pipe


# ---------------------------------------------------------------------------
# Pure matcher: vault_fills
# ---------------------------------------------------------------------------


def test_vault_unit_mapping() -> None:
    """Vault spellings map onto the canonical ÖNORM-style unit; unknown stays
    None (never guessed, never coerced)."""
    assert map_vault_unit("m³") == "m³"
    assert map_vault_unit("m2") == "m²"
    assert map_vault_unit("Stk") == "Stk"
    assert map_vault_unit("stk") == "Stk"
    assert map_vault_unit("pauschal") == "pauschal"
    assert map_vault_unit("PA") == "pauschal"
    assert map_vault_unit("Sackmeter") is None
    assert map_vault_unit(None) is None


def test_confirmed_matching_record_fills_as_historical() -> None:
    """(a) confirmed + matching -> HISTORICAL fill with reviewed_by + citation."""
    tender = _tender()
    pos = tender.by_number(BETON)
    assert pos is not None
    record = _vault_record("Stahlbeton C25/30 liefern und einbauen")
    fills = vault_fills(
        [pos], [record], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    assert len(fills) == 1
    fill = fills[0]
    assert fill.position_number == BETON
    assert fill.origin is PriceOrigin.HISTORICAL
    assert fill.reviewed_by == "hans@certus.example.com"
    assert fill.citation is not None
    assert fill.citation.source_document_id == "lv-2024.xlsx"
    assert fill.citation.clause == "S. 3, Zeile 12"
    assert fill.citation.snippet == "Stahlbeton C25/30 liefern und einbauen"
    assert fill.unit_price == Decimal("185.42")
    assert fill.confidence == pytest.approx(0.90)
    assert "vault bridge: user-confirmed Eigenpreis" in (fill.notes or "")
    assert str(record.id) in (fill.notes or "")
    # identity copied verbatim from the tender position
    assert fill.kurztext == pos.kurztext
    assert fill.quantity == pos.quantity
    assert fill.unit == pos.unit
    assert fill.item_type is pos.item_type


def test_fills_fall_back_to_price_raw_when_not_valorized() -> None:
    """price_valorized wins; price_raw is the fallback (2dp HALF_UP)."""
    tender = _tender()
    pos = tender.by_number(BETON)
    assert pos is not None
    record = _vault_record("Stahlbeton C25/30 liefern und einbauen", price_valorized=None)
    fills = vault_fills(
        [pos], [record], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    assert fills[0].unit_price == Decimal("180.00")


def test_unconfirmed_records_never_used() -> None:
    """(b) a record without 'user-confirmed' in quality is never used."""
    tender = _tender()
    pos = tender.by_number(BETON)
    assert pos is not None
    record = _vault_record("Stahlbeton C25/30 liefern und einbauen", quality=["valorized:stub"])
    fills = vault_fills(
        [pos], [record], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    assert fills == []


def test_unconfirmed_record_before_confirmed_never_corrupts_the_fill() -> None:
    """Index-aliasing regression: a non-confirmed record EARLIER in the list
    must never shift which record fills the position. The pre-fix bug built
    candidates with an index into the FULL records list but looked the fill
    record up in the FILTERED confirmed list: with one unconfirmed record
    in front, the fill read the WRONG record (or IndexError'd)."""
    tender = _tender()
    pos = tender.by_number(BETON)
    assert pos is not None
    unconfirmed_id = uuid.uuid4()
    confirmed_id = uuid.uuid4()
    unconfirmed = VaultRecord(
        id=unconfirmed_id,
        position_text="Stahlbeton C25/30 liefern und einbauen",
        gaeb_code=BETON,
        unit="m3",
        price_raw=Decimal("99.00"),
        date=date(2025, 3, 10),
        provenance={"doc": "unconfirmed.xlsx", "page": 3, "line": 12},
        quality=["valorized:stub"],
    )
    confirmed = _vault_record(
        "Stahlbeton C25/30 liefern und einbauen",
        price_raw="180.00",
        price_valorized="185.42",
    )
    confirmed.id = confirmed_id
    fills = vault_fills(
        [pos],
        [unconfirmed, confirmed],
        reviewed_by="hans@certus.example.com",
        tender_date=TENDER_DATE,
    )
    assert len(fills) == 1
    fill = fills[0]
    # the CONFIRMED record's price fills, and its identity lands in the notes
    assert fill.unit_price == Decimal("185.42")
    assert str(confirmed_id) in (fill.notes or "")
    assert str(unconfirmed_id) not in (fill.notes or "")


def test_unit_mismatch_and_unmappable_unit_skipped() -> None:
    """(c) differing or unmappable units are skipped, never converted."""
    tender = _tender()
    pos = tender.by_number(BETON)  # m3
    assert pos is not None
    tonne = _vault_record("Stahlbeton C25/30 liefern und einbauen", unit="t")
    sackmeter = _vault_record("Stahlbeton C25/30 liefern und einbauen", unit="Sackmeter")
    assert vault_fills([pos], [tonne], reviewed_by="x", tender_date=TENDER_DATE) == []
    assert vault_fills([pos], [sackmeter], reviewed_by="x", tender_date=TENDER_DATE) == []


def test_mapped_unit_canonical_matches_tender_spelling() -> None:
    """Vault 'm³' maps to tender 'm3' and the fill is allowed."""
    tender = _tender()
    pos = tender.by_number(BETON)
    assert pos is not None
    record = _vault_record("Stahlbeton C25/30 liefern und einbauen", unit="m³")
    fills = vault_fills(
        [pos], [record], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    assert len(fills) == 1


def test_superscript_position_fills_from_ascii_vault_record() -> None:
    """Unit-correctness chain: a position spelled 'm²' receives a vault fill
    when the confirmed record stores 'm2' — both normalize to canonical m²
    (the old case-folded raw comparison could never match them)."""
    tender = _tender()
    pos = tender.by_number(PFLASTER)
    assert pos is not None
    assert pos.unit == "m2"
    # A superscript position (GAEB adapter canonical spelling).
    from spec.contracts.tender import Position

    sup = Position(
        hauptgruppe=pos.hauptgruppe,
        obergruppe=pos.obergruppe,
        leistungsgruppe=pos.leistungsgruppe,
        unterleistungsgruppe=pos.unterleistungsgruppe,
        ordinal=pos.ordinal,
        index=pos.index,
        kurztext=pos.kurztext,
        quantity=pos.quantity,
        unit="m²",
        item_type=pos.item_type,
    )
    record = _vault_record("Spezialpflaster Naturstein", unit="m2", gaeb_code=None)
    fills = vault_fills(
        [sup], [record], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    assert len(fills) == 1
    assert fills[0].unit == "m²"
    assert fills[0].unit_price == Decimal("185.42")


def test_code_match_beats_fuzzy_text() -> None:
    """Exact GAEB code match wins over a text-only match for the position."""
    tender = _tender()
    pos = tender.by_number(PFLASTER)
    assert pos is not None
    exact = _vault_record("Spezialpflaster Naturstein", gaeb_code=PFLASTER, unit="m2")
    fuzzy = _vault_record("Spezialpflaster Naturstein verlegen", gaeb_code=None, unit="m2")
    fills = vault_fills(
        [pos], [fuzzy, exact], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    assert len(fills) == 1
    assert str(exact.id) in (fills[0].notes or "")


def test_below_threshold_text_never_fills() -> None:
    """Fuzzy text below the threshold (75) is skipped."""
    tender = _tender()
    pos = tender.by_number(BETON)
    assert pos is not None
    unrelated = _vault_record("Gartenzaun riefern impraegniert", gaeb_code=None)
    assert unrelated.position_text != pos.kurztext
    fills = vault_fills([pos], [unrelated], reviewed_by="x", tender_date=TENDER_DATE)
    assert fills == []
    assert TEXT_MATCH_THRESHOLD == 75


def test_record_never_reused_for_two_positions() -> None:
    """One confirmed record fills exactly ONE position, even if both match."""
    tender = _tender()
    pos = tender.by_number(BETON)
    assert pos is not None
    record = _vault_record("Stahlbeton C25/30 liefern und einbauen")
    fills = vault_fills(
        [pos, pos], [record], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    assert len(fills) == 1


# ---------------------------------------------------------------------------
# Pipeline application: apply_vault_fills
# ---------------------------------------------------------------------------


def test_apply_vault_fills_updates_unpriced_bookkeeping(tmp_path: Path) -> None:
    """(d) a fill lands in priced_lv, leaves unpriced_ids, stage unchanged."""
    pipe = _run_partial_to_reconciled(tmp_path)
    assert PFLASTER in pipe.unpriced_ids
    pos = pipe.tender.by_number(PFLASTER)
    assert pos is not None
    record = _vault_record("Spezialpflaster Naturstein", unit="m2", gaeb_code=None)
    fills = vault_fills(
        [pos], [record], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    assert len(fills) == 1

    filled = pipe.apply_vault_fills(fills)

    assert filled == [PFLASTER]
    assert PFLASTER not in pipe.unpriced_ids
    assert PFLASTER in {p.position_number for p in pipe.priced_lv.positions}
    assert pipe.stage is PipelineStage.RECONCILED, "apply_vault_fills must not transition"
    entries = read_entries(pipe.ledger_path)
    last = entries[-1]
    assert last.event is Event.DECISION
    assert "vault bridge: 1 unpriced positions filled" in last.summary
    assert "reviewed_by=hans@certus.example.com" in last.summary
    assert "domains/construction/pricing_agent/bridge.py" in last.citations


def test_apply_vault_fills_already_priced_position_raises(tmp_path: Path) -> None:
    """(e) a fill for an already-priced position is rejected."""
    pipe = _run_partial_to_reconciled(tmp_path)
    priced_number = BETON
    assert priced_number not in pipe.unpriced_ids
    pos = pipe.tender.by_number(priced_number)
    assert pos is not None
    record = _vault_record("Stahlbeton C25/30 liefern und einbauen")
    fills = vault_fills(
        [pos], [record], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    with pytest.raises(ValueError, match="already-priced"):
        pipe.apply_vault_fills(fills)


def test_fill_unit_mismatch_against_lv_raises(tmp_path: Path) -> None:
    """A fill whose unit differs from the LV position is rejected."""
    pipe = _run_partial_to_reconciled(tmp_path)
    assert PFLASTER in pipe.unpriced_ids
    wrong = PricedPosition(
        position_number=PFLASTER,
        kurztext="Spezialpflaster Naturstein",
        quantity=Decimal("120.000"),
        unit="m3",  # the LV position is m2
        unit_price=Decimal("41.50"),
        origin=PriceOrigin.HISTORICAL,
        reviewed_by="hans@certus.example.com",
    )
    with pytest.raises(ValueError, match="does not match LV unit"):
        pipe.apply_vault_fills([wrong])


def test_compliance_gate_sees_filled_position_as_priced(tmp_path: Path) -> None:
    """(f) after the fill, R1 no longer KOs the position (real rulebook)."""
    pytest.importorskip("domains.construction.compliance.rulebook")
    from domains.construction.compliance import run_rulebook

    pipe = _run_partial_to_reconciled(tmp_path)
    before = run_rulebook(
        pipe.priced_lv,
        tender=pipe.tender,
        unpriced_ids=pipe.unpriced_ids,
        preisspiegel=pipe.preisspiegel,
        quotes=pipe.quotes,
    )
    assert PFLASTER in {v.position_number for v in before.ko_violations}

    pos = pipe.tender.by_number(PFLASTER)
    assert pos is not None
    record = _vault_record("Spezialpflaster Naturstein", unit="m2", gaeb_code=None)
    fills = vault_fills(
        [pos], [record], reviewed_by="hans@certus.example.com", tender_date=TENDER_DATE
    )
    pipe.apply_vault_fills(fills)

    after = run_rulebook(
        pipe.priced_lv,
        tender=pipe.tender,
        unpriced_ids=pipe.unpriced_ids,
        preisspiegel=pipe.preisspiegel,
        quotes=pipe.quotes,
    )
    assert PFLASTER not in {v.position_number for v in after.ko_violations}


# ---------------------------------------------------------------------------
# Contract regression
# ---------------------------------------------------------------------------


def test_historical_origin_requires_reviewed_by() -> None:
    """(g) FROZEN contract: HISTORICAL without reviewed_by is rejected."""
    with pytest.raises(ValidationError):
        PricedPosition(
            position_number=BETON,
            kurztext="Stahlbeton C25/30 liefern und einbauen",
            quantity=Decimal("45.500"),
            unit="m3",
            unit_price=Decimal("185.00"),
            origin=PriceOrigin.HISTORICAL,
            reviewed_by=None,
        )
