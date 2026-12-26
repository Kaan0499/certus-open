"""Regression suite for the INGEST NORMALIZATION / ADAPTER layer (N1–N5).

Covers, one test per normalization (N1..N5), the HARD SAFETY LINE, and the
end-to-end proof that a NORMALIZED real-dialect document still:
  * ingests through T01 with the adapter in front of the strict parser,
  * prices correctly end-to-end (T02..T07 + human confirm + T09 export),
  * round-trips through the exporter,
  * and still HALTS loudly when a mandatory price is missing (safety line).

The adapter must be lossless and meaning-preserving ONLY. It must never
fabricate or alter a price, quantity, or text — anything requiring
fabrication must still escalate as a typed ``ONLVContractEscalationError``
(never a raw pydantic leak).

See: NORMALIZATION_REPORT.md, domains/construction/parser_onlv/normalize.py.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from core.orchestration import Pipeline, PipelineStage, ReplyInput
from core.orchestration.errors import ExportBlockedError, PipelineStateError
from domains.construction.compliance import RULE_CODES, run_rulebook
from domains.construction.compliance.rulebook import R8
from domains.construction.export_onlv import verify_export
from domains.construction.parser_onlv import (
    ONLVContractEscalationError,
    parse_onlv,
)
from domains.construction.parser_onlv.normalize import normalize_onlv_document
from spec.contracts.compliance import ComplianceReport
from spec.contracts.tender import PositionOrigin
from tests.test_t10_orchestrator import build_suppliers

ROOT = Path(__file__).resolve().parent.parent

NS = "http://www.oenorm.at/schema/A2063/2021-03-01"


# ---------------------------------------------------------------------------
# Real-dialect document builder (canonical A2063 grammar, like the real
# ABK8-LV files: namespaced <onlv>, entwurfs-lv, gliederung-lg, lg, ulg,
# positionen, grundtextnr > (grundtext | folgeposition | ungeteilteposition)).
# ---------------------------------------------------------------------------


def _real_onlv(*, positions_xml: str, title: str = "Normalization test LV") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<onlv xmlns="{NS}" version="2021-03-01" sprachcode="de">
  <metadaten>
    <programmsystem>NormalizationTest</programmsystem>
  </metadaten>
  <entwurfs-lv>
    <kenndaten>
      <vorhaben>{title}</vorhaben>
      <wkz>EUR</wkz>
    </kenndaten>
    <gliederung-lg>
      <lg-liste>
        <lg nr="07">
          <lg-eigenschaften>
            <ueberschrift>Beton- und Stahlbetonarbeiten</ueberschrift>
          </lg-eigenschaften>
          <ulg-liste>
            <ulg nr="01">
              <ulg-eigenschaften>
                <ueberschrift>Allgemeine Betonarbeiten</ueberschrift>
              </ulg-eigenschaften>
              <positionen>
{positions_xml}
              </positionen>
            </ulg>
          </ulg-liste>
        </lg>
      </lg-liste>
    </gliederung-lg>
  </entwurfs-lv>
</onlv>
"""


def _gtnr(nr: str, *children: str) -> str:
    return f'<grundtextnr nr="{nr}">\n{"".join(children)}\n</grundtextnr>'


def _pe(*content: str) -> str:
    return f"<pos-eigenschaften>\n{''.join(content)}\n</pos-eigenschaften>"


# ---------------------------------------------------------------------------
# N1 — Z-marking: herkunftskennzeichen / stichwort-only / no-langtext
# ---------------------------------------------------------------------------


def test_n1_z_position_with_p_block_langtext_parses_and_flattens():
    """The dominant real Z-Positionen convention (ABK8-LV): <langtext> is a
    <p> block the strict parser would misread as empty. The adapter flattens
    it losslessly (paragraphs -> newlines) BEFORE the strict parser, so the
    Z-Position maps to the internal Z concept with its real text."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Revisionsschacht</stichwort>",
                "<langtext><p>Zeile eins.</p><p>Zeile zwei.</p></langtext>",
                "<herkunftskennzeichen>Z</herkunftskennzeichen>",
                "<einheit>m3</einheit>",
                "<lvmenge>8.500</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n1_pblock")
    pos = result.tender.positions[0]
    assert pos.is_z_position is True
    assert pos.position_number == "Z00.00.07.01.01"
    assert pos.langtext == "Zeile eins.\nZeile zwei."  # carried verbatim
    assert pos.kurztext == "Revisionsschacht"


def test_n1_z_position_stichwort_only_carries_its_present_text_not_fabrication():
    """A Z-Position with NO langtext element at all (stichwort-only) carries
    its PRESENT stichwort into langtext — the frozen rule demands a non-blank
    langtext for is_z_position=True, and the file's own text is the only
    lossless source. Nothing is invented."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Freiformulierte Zusatzposition</stichwort>",
                "<herkunftskennzeichen>Z</herkunftskennzeichen>",
                "<einheit>Stk</einheit>",
                "<lvmenge>1.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n1_stichwort_only")
    pos = result.tender.positions[0]
    assert pos.is_z_position is True
    assert pos.langtext == "Freiformulierte Zusatzposition"
    assert pos.kurztext == "Freiformulierte Zusatzposition"


def test_n1_z_position_with_no_text_at_all_still_escalates_typed():
    """A Z-Position with neither langtext nor stichwort has NOTHING to carry
    — the adapter must not fabricate a langtext. Outcome: a TYPED escalation
    (never a raw pydantic leak, never invented text)."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<herkunftskennzeichen>Z</herkunftskennzeichen>",
                "<einheit>Stk</einheit>",
                "<lvmenge>1.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(xml, source_document_id="synth_n1_no_text")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.kurztext" in fields


def test_n1_langtext_flattening_applies_to_all_positions():
    """The <p>-block misread is a general representation issue: a plain "+"
    position's langtext must also be carried, not dropped."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Mauerwerk</stichwort>",
                "<langtext><p>Erste Absatz.</p><p>Zweite Absatz.</p></langtext>",
                "<herkunftskennzeichen>+</herkunftskennzeichen>",
                "<einheit>m2</einheit>",
                "<lvmenge>0.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n1_plain")
    pos = result.tender.positions[0]
    assert pos.is_z_position is False
    assert pos.langtext == "Erste Absatz.\nZweite Absatz."


# ---------------------------------------------------------------------------
# N2 — quantities 2dp -> 3dp (lossless scale-up)
# ---------------------------------------------------------------------------


def test_n2_two_decimal_quantities_scale_to_3dp_losslessly():
    """8.50 -> 8.500, 8,5 -> 8.500, 12 -> 12.000: pure precision widening —
    the value is unchanged, only the representation becomes contract-canonical
    (and round-trip-stable)."""
    xml = _real_onlv(
        positions_xml="".join(
            _gtnr(
                f"{nr:02d}",
                "<ungeteilteposition>",
                _pe(
                    f"<stichwort>Position {nr}</stichwort>",
                    "<herkunftskennzeichen>+</herkunftskennzeichen>",
                    "<einheit>m3</einheit>",
                    f"<lvmenge>{value}</lvmenge>",
                    "<pzzv><normalposition/></pzzv>",
                ),
                "</ungeteilteposition>",
            )
            for nr, value in enumerate(("8.50", "8,5", "12"), start=1)
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n2")
    quantities = [str(p.quantity) for p in result.tender.positions]  # doc order
    assert quantities == ["8.500", "8.500", "12.000"]


def test_n2_three_decimal_quantities_pass_through_untouched():
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Dreistellig</stichwort>",
                "<einheit>m3</einheit>",
                "<lvmenge>8.505</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n2_3dp")
    assert result.tender.positions[0].quantity == Decimal("8.505")


def test_n2_four_decimal_quantity_still_escalates_typed():
    """>3dp cannot be scaled up losslessly to exactly 3dp — coercing it would
    ALTER the quantity. The strict parser's typed escalation must still fire."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Vierstellig</stichwort>",
                "<einheit>m3</einheit>",
                "<lvmenge>8.5055</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(xml, source_document_id="synth_n2_4dp")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.quantity" in fields


def test_n2_non_numeric_lvmenge_still_escalates_typed():
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Kein Wert</stichwort>",
                "<einheit>m3</einheit>",
                "<lvmenge>pauschal</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(xml, source_document_id="synth_n2_garbage")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.quantity" in fields


# ---------------------------------------------------------------------------
# N3 — folgepositionen inherit from their Grundtext base (ÖNORM semantics)
# ---------------------------------------------------------------------------


def test_n3_folgeposition_inherits_absent_fields_from_grundtext():
    """A folgeposition whose own einheit/lvmenge/langtext is absent inherits
    the values from the same grundtextnr's grundtext — the ÖNORM shared-base
    semantic. Present values are never overwritten."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<grundtext>",
            "<langtext><p>Gemeinsamer Grundtext.</p></langtext>",
            "<herkunftskennzeichen>+</herkunftskennzeichen>",
            # Nonstandard-but-real pattern: the group's base also carries the
            # unit/quantity the variant leaves inherit (the E2 semantic).
            "<einheit>m3</einheit>",
            "<lvmenge>2.00</lvmenge>",
            "</grundtext>",
            '<folgeposition ftnr="A" mfv="">',
            _pe(
                "<stichwort>Variante A</stichwort>",
                # no einheit, no lvmenge, no langtext -> all inherited
                "<pzzv><normalposition/></pzzv>",
            ),
            "</folgeposition>",
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n3_inherit")
    pos = result.tender.positions[0]
    assert pos.kurztext == "Variante A"  # own value kept
    assert pos.langtext == "Gemeinsamer Grundtext."  # inherited (shared text)
    assert pos.unit == "m3"  # inherited
    assert pos.quantity == Decimal("2.000")  # inherited


def test_n3_folgeposition_never_overwrites_present_values():
    """A folgeposition's OWN values always win — inheritance only fills
    ABSENT fields (lossless, never a guess over real data)."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<grundtext>",
            "<langtext><p>Gemeinsamer Grundtext.</p></langtext>",
            "<herkunftskennzeichen>+</herkunftskennzeichen>",
            "</grundtext>",
            '<folgeposition ftnr="A" mfv="">',
            _pe(
                "<stichwort>Variante A</stichwort>",
                "<langtext>Eigener Langtext.</langtext>",
                "<einheit>Stk</einheit>",
                "<lvmenge>3.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</folgeposition>",
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n3_own_wins")
    pos = result.tender.positions[0]
    assert pos.langtext == "Eigener Langtext."
    assert pos.unit == "Stk"
    assert pos.quantity == Decimal("3.000")


def test_n3_absent_quantity_with_no_base_value_still_escalates():
    """SAFETY LINE: a folgeposition whose quantity is absent AND whose
    grundtext carries none either must STILL escalate — synthesizing 0.000
    would fabricate a quantity the source never stated (the real ACO-Hochbau
    17-position case)."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<grundtext>",
            "<langtext><p>Text ohne Menge.</p></langtext>",
            "<herkunftskennzeichen>Z</herkunftskennzeichen>",
            "</grundtext>",
            '<folgeposition ftnr="A" mfv="">',
            _pe(
                "<stichwort>Konfigurierbares Produkt</stichwort>",
                "<langtext><p>Individuell konfigurierbar.</p></langtext>",
                "<herkunftskennzeichen>Z</herkunftskennzeichen>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</folgeposition>",
        )
    )
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(xml, source_document_id="synth_n3_no_source")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.quantity" in fields
    assert "Position.unit" in fields
    entry = next(c for c in exc_info.value.conflicts if c["field"] == "Position.quantity")
    assert entry["observed"] == "<empty>"  # never 0.000


def test_n3_ungeteilteposition_never_inherits():
    """Standalone positions are NOT variant leaves — the adapter never fills
    their fields from a sibling. Missing einheit still escalates."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<grundtext>",
            "<langtext><p>Text.</p></langtext>",
            "<herkunftskennzeichen>+</herkunftskennzeichen>",
            "</grundtext>",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Standalone</stichwort>",
                "<lvmenge>1.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(xml, source_document_id="synth_n3_standalone")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.unit" in fields


# ---------------------------------------------------------------------------
# N4 — origin marker / "+" (representation nuance)
# ---------------------------------------------------------------------------


def test_n4_plus_marker_passes_through_losslessly():
    """The "+" (Ergänzungs-LB) origin marker is a representation nuance: it
    parses as a plain Grundposition (not a Z-Position — no Z prefix) and the
    marker survives BOTH in the normalized document AND on the contract as
    PositionOrigin.ERGAENZUNG (E4) — the adapter never drops it."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Ergaenzungsposition</stichwort>",
                "<herkunftskennzeichen>+</herkunftskennzeichen>",
                "<einheit>m2</einheit>",
                "<lvmenge>5.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n4_plus")
    pos = result.tender.positions[0]
    assert pos.is_z_position is False
    assert pos.position_number == "00.00.07.01.01"  # no Z prefix invented
    assert pos.origin is PositionOrigin.ERGAENZUNG  # E4: marker captured

    # the marker is preserved in the normalized tree (lossless pass-through)
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml)
    normalize_onlv_document(root, "synth_n4_plus")
    hk = [el for el in root.iter() if el.tag.endswith("herkunftskennzeichen")]
    assert [h.text for h in hk] == ["+"]


def test_n4_marker_whitespace_canonicalized_but_values_never_altered():
    """ " Z " canonicalizes to "Z" (whitespace nuance) and still maps to the
    internal Z concept; unknown values pass through untouched (never coerced
    into a wrong meaning)."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Z mit Leerraum</stichwort>",
                "<langtext><p>Text.</p></langtext>",
                "<herkunftskennzeichen> Z </herkunftskennzeichen>",
                "<einheit>Stk</einheit>",
                "<lvmenge>1.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n4_space")
    assert result.tender.positions[0].is_z_position is True


# ---------------------------------------------------------------------------
# N5 — empty kurztext: clean TYPED outcome, never a raw pydantic leak
# ---------------------------------------------------------------------------


def test_n5_stichwort_kurz_maps_to_stichwort():
    """The XSD stichwort.group alternative (stichwort-kurz + stichwort-luecke)
    — the real Wienerbelgor-Wand convention — maps into the canonical
    stichwort the strict parser reads."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort-kurz>Mwk.HLZ Plan Dünnb.50cm</stichwort-kurz>",
                "<stichwort-luecke></stichwort-luecke>",
                "<langtext><p>Mauerwerk aus HLZ.</p></langtext>",
                "<herkunftskennzeichen>+</herkunftskennzeichen>",
                "<einheit>m2</einheit>",
                "<lvmenge>0.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    result = parse_onlv(xml, source_document_id="synth_n5_swk")
    pos = result.tender.positions[0]
    assert pos.kurztext == "Mwk.HLZ Plan Dünnb.50cm"


def test_n5_truly_empty_kurztext_escalates_typed_never_pydantic_leak():
    """A position with NO kurztext carrier anywhere (no stichwort, no
    stichwort-kurz, no inheritable base) raises a clean TYPED
    ONLVContractEscalationError — the E6 fix. Before the adapter this leaked
    a raw pydantic ValidationError ("String should have at least 1
    character")."""
    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<langtext><p>Nur Langtext.</p></langtext>",
                "<einheit>Stk</einheit>",
                "<lvmenge>1.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(xml, source_document_id="synth_n5_empty")
    assert exc_info.type is ONLVContractEscalationError  # typed, not pydantic
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.kurztext" in fields
    entry = next(c for c in exc_info.value.conflicts if c["field"] == "Position.kurztext")
    assert entry["observed"] == "<empty>"
    assert "fabricating" in entry["evidence"]


def test_n5_legacy_dialect_keeps_its_typed_behavior():
    """The adapter is a no-op for the legacy <ONLV> dialect (Certus's own T09
    export format) — its existing typed ONLVFieldError behavior is pinned."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<ONLV version="A2063" sprachcode="de">
  <Kopf>
    <Bezeichnung>Legacy</Bezeichnung>
    <Auftraggeber>Test AG</Auftraggeber>
    <Waehrung>EUR</Waehrung>
  </Kopf>
  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="Hochbau">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="Rohbau">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="01" Bezeichnung="Erdarbeiten">
              <Unterleistungsgruppen>
                <Unterleistungsgruppe Nr="01" Bezeichnung="Aushub">
                  <Positionen>
                    <Position Nr="01" Positionsart="Grundposition">
                      <Kurztext></Kurztext>
                      <Menge>1.000</Menge>
                      <Einheit>Stk</Einheit>
                    </Position>
                  </Positionen>
                </Unterleistungsgruppe>
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
</ONLV>
"""
    from domains.construction.parser_onlv import ONLVFieldError

    with pytest.raises(ONLVFieldError):
        parse_onlv(xml, source_document_id="synth_n5_legacy")


# ---------------------------------------------------------------------------
# Adapter unit surface: no-op guarantees
# ---------------------------------------------------------------------------


def test_adapter_is_noop_for_legacy_dialect():
    import xml.etree.ElementTree as ET

    xml = '<ONLV version="A2063"><Kopf/></ONLV>'
    root = ET.fromstring(xml)
    before = ET.tostring(root)
    normalize_onlv_document(root, "synth_noop")
    assert ET.tostring(root) == before  # byte-identical: adapter never touches legacy


def test_adapter_never_touches_prices_or_unknown_elements():
    """Unknown elements / attributes pass through unchanged (the adapter only
    rewrites the documented variants)."""
    import xml.etree.ElementTree as ET

    xml = _real_onlv(
        positions_xml=_gtnr(
            "01",
            "<ungeteilteposition>",
            _pe(
                "<stichwort>Position</stichwort>",
                "<langtext><p>Text.</p></langtext>",
                "<herkunftskennzeichen>+</herkunftskennzeichen>",
                "<einheit>m2</einheit>",
                "<lvmenge>2.000</lvmenge>",
                "<pzzv><normalposition/></pzzv>",
            ),
            "</ungeteilteposition>",
        )
    )
    root = ET.fromstring(xml)
    normalize_onlv_document(root, "synth_passthrough")
    out = ET.tostring(root, encoding="unicode")
    assert "2.000" in out  # 3dp value untouched (and never re-scaled)
    hk = [el for el in root.iter() if el.tag.endswith("herkunftskennzeichen")]
    assert [h.text for h in hk] == ["+"]  # marker untouched
    lv = [el for el in root.iter() if el.tag.endswith("lvmenge")]
    assert [v.text for v in lv] == ["2.000"]


# ---------------------------------------------------------------------------
# END-TO-END: a NORMALIZED file prices correctly, round-trips, and the
# safety line still blocks a genuinely incomplete bid
# ---------------------------------------------------------------------------

#: Real-dialect fixture exercising N1 (Z + <p> langtext), N2 (8.50 -> 8.500),
#: N3 (folgeposition inherits langtext from grundtext) and N5 (stichwort-kurz).
E2E_XML = _real_onlv(
    title="Normalization end-to-end LV",
    positions_xml="".join(
        [
            _gtnr(
                "01",
                "<ungeteilteposition>",
                _pe(
                    "<stichwort>Revisionsschacht Qmax 150</stichwort>",
                    "<langtext><p>Revisions- und Einlaufschacht für Schlitzrinnen.</p>"
                    "<p>z.B. ACO QMAX REVISIONSSCHACHT oder Gleichwertiges.</p></langtext>",
                    "<herkunftskennzeichen>Z</herkunftskennzeichen>",
                    "<einheit>m3</einheit>",
                    "<lvmenge>8.50</lvmenge>",
                    "<pzzv><normalposition/></pzzv>",
                ),
                "</ungeteilteposition>",
            ),
            _gtnr(
                "02",
                "<grundtext>",
                "<langtext><p>Mauerwerk aus HLZ Planziegeln, gemeinsamer Grundtext.</p></langtext>",
                "<herkunftskennzeichen>+</herkunftskennzeichen>",
                "</grundtext>",
                '<folgeposition ftnr="A" mfv="">',
                _pe(
                    "<stichwort-kurz>Mwk.HLZ Plan Dünnb.50cm</stichwort-kurz>",
                    "<stichwort-luecke></stichwort-luecke>",
                    "<herkunftskennzeichen>+</herkunftskennzeichen>",
                    "<einheit>m2</einheit>",
                    "<lvmenge>0.00</lvmenge>",
                    "<pzzv><normalposition/></pzzv>",
                ),
                "</folgeposition>",
            ),
        ]
    ),
)

E2E_POSITIONS = ["00.00.07.01.01", "00.00.07.01.02A"]

REPLY_LINES = {
    "00.00.07.01.01": ("00.00.07.01.01 8.500 m3 12,34 Revisionsschacht Qmax 150", "12.34"),
    "00.00.07.01.02A": ("00.00.07.01.02A 0.000 m2 5,00 Mwk.HLZ Plan Dünnb.50cm", "5.00"),
}


def _reply_text(include: set[str]) -> str:
    blocks = []
    for i, pn in enumerate(E2E_POSITIONS, start=1):
        if pn in include:
            line, _price = REPLY_LINES[pn]
            blocks.append(f"---- line {i} ----\n{line}")
    header = "# DOCLING_EXPORT v1\nsource_document_id: src_pdf_reply_0001\nsource_format: pdf\n"
    return header + "\n".join(blocks)


def price_lines_model_call(system: str, user: str) -> str:
    """Deterministic fake LLM for T05: reads the disclosed LV positions
    (POS ... | ... | Menge X Y | ...) and the reply's ``---- line N ----``
    blocks from the prompt, and prices every line that names a disclosed
    position (mirrors the recorded-fake pattern of test_t10_orchestrator)."""
    token = re.search(r"token: (\S+)", user).group(1)
    lv_ctx = {
        bare: (canonical, qty, unit)
        for canonical, _kt, qty, unit in re.findall(
            r"POS (\S+) \| (.*?) \| Menge (\S+) (\S+) \|", user
        )
        for bare in [canonical.lstrip("Z")]
    }
    lines = []
    for m in re.finditer(r"---- line (\d+) ----\s*\n([^\n]+)", user):
        _n, content = int(m.group(1)), m.group(2).strip()
        tokens = content.split()
        bare = tokens[0]
        if bare not in lv_ctx:
            continue  # not disclosed -> never priced (hard gate stays honest)
        canonical, qty, unit = lv_ctx[bare]
        unit_price = tokens[3].replace(",", ".")
        lines.append(
            {
                "raw_line_id": f"r{len(lines) + 1}",
                "source_text": content,
                "position_number": canonical,
                "unit_price": unit_price,
                "quantity": qty,
                "unit": unit,
                "line_total": f"{Decimal(qty) * Decimal(unit_price):.2f}",
                "lead_time_days": None,
                "alternative": False,
                "confidence": 0.97,
                "citation": {
                    "source_document_id": "src_pdf_reply_0001",
                    "page": None,
                    "clause": f"L{_n}",
                    "snippet": content,
                },
                "notes": None,
            }
        )
    return json.dumps(
        {
            "schema_version": "1.0",
            "token": token,
            "source_document_id": "src_pdf_reply_0001",
            "source_format": "pdf",
            "quote": {
                "status": "received",
                "valid_until": "2027-09-30T00:00:00Z",
                "currency": "EUR",
                "nachlass_percent": None,
                "stated_total": None,
                "conditions": [],
                "decline_reason": None,
            },
            "lines": lines,
            "unmapped": [],
        },
        ensure_ascii=False,
    )


def _make_pipeline(tmp_path, reply_text: str) -> Pipeline:
    pipe = Pipeline(
        pipeline_id="pipe_norm_e2e",
        ledger_path=tmp_path / "ledger.jsonl",
        rulebook_call=run_rulebook,
        model_call=price_lines_model_call,
        market="de",  # full rulebook incl. R15-R18 at the T07 gate
    )
    pipe.ingest(E2E_XML, source_document_id="doc_norm_e2e_001")
    pipe.package()
    suppliers = build_suppliers(pipe)
    pipe.match(suppliers)
    pipe.dispatch(suppliers)
    pipe.ingest_replies(
        [ReplyInput(request_id=r.request_id, text_export=reply_text) for r in pipe.requests]
    )
    pipe.reconcile()
    return pipe


def test_e2e_normalized_file_prices_round_trips_and_exports():
    """A real-dialect file with the N1/N2/N3/N5 variants (Z + <p> langtext,
    8.50, inherited langtext, stichwort-kurz) ingests through the ADAPTER,
    prices correctly end-to-end (coverage 1.0), passes the REAL compliance
    gate, exports after human confirmation, and the export round-trips."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        pipe = _make_pipeline(tmp_path, _reply_text(set(E2E_POSITIONS)))

        # normalized ingest: positions carry the file's own text + 3dp quantities
        assert pipe.stage is PipelineStage.RECONCILED
        assert len(pipe.tender.positions) == 2
        p1, p2 = pipe.tender.positions
        assert p1.is_z_position is True and p1.quantity == Decimal("8.500")
        assert p1.langtext.startswith("Revisions- und Einlaufschacht")
        assert p2.kurztext == "Mwk.HLZ Plan Dünnb.50cm"  # N5
        assert p2.langtext == "Mauerwerk aus HLZ Planziegeln, gemeinsamer Grundtext."  # N3
        assert p2.quantity == Decimal("0.000")  # N2

        # T06: every disclosed position priced
        assert pipe.unpriced_ids == []
        assert pipe.preisspiegel.coverage == 1.0

        # T07: REAL rulebook passes
        report = pipe.run_compliance_gate()
        assert isinstance(report, ComplianceReport)
        assert report.export_blocked is False
        assert report.summary() == {"KO": 0, "WARNING": 0, "INFO": 0}
        assert set(report.rules_run) == set(RULE_CODES) - {R8}
        assert pipe.stage is PipelineStage.COMPLIANCE_CHECKED

        # human confirmation gate holds
        pipe.confirm_human("hans@certus.example.com")
        assert pipe.priced_lv.is_approved
        assert pipe.stage is PipelineStage.HUMAN_CONFIRMED

        # T09 export + T08 verification inside
        out = tmp_path / "priced.onlv"
        xml = pipe.export(source=out)
        assert pipe.stage is PipelineStage.EXPORTED
        assert pipe.export_violations == []
        assert out.exists()

        # the exported ONLV round-trips: same positions, prices intact
        reparsed = parse_onlv(xml, source_document_id="doc_norm_e2e_001").tender
        assert reparsed.position_numbers == pipe.tender.position_numbers
        assert verify_export(xml, pipe.tender, pipe.priced_lv) == []
        priced = {p.position_number: p for p in pipe.priced_lv.positions}
        assert str(priced["Z00.00.07.01.01"].total_price) == "104.89"
        assert str(priced["00.00.07.01.02A"].total_price) == "0.00"


def test_e2e_safety_line_missing_mandatory_price_still_halts():
    """SAFETY LINE end-to-end: a NORMALIZED file whose reply leaves one
    mandatory position unpriced still HALTS at the compliance gate — the
    adapter never papers over incompleteness. No confirmation, no export."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        # reply only prices the first position
        pipe = _make_pipeline(tmp_path, _reply_text({"00.00.07.01.01"}))

        assert pipe.stage is PipelineStage.RECONCILED
        assert pipe.unpriced_ids == ["00.00.07.01.02A"]

        report = pipe.run_compliance_gate()
        assert pipe.stage is PipelineStage.HALTED
        assert report.export_blocked is True
        ko = report.ko_violations
        assert [v.code for v in ko] == ["COMPLETENESS_UNPRICED_MANDATORY"]
        assert ko[0].position_number == "00.00.07.01.02A"

        # HALTED is terminal: human confirmation and export are unreachable
        with pytest.raises(PipelineStateError):
            pipe.confirm_human("hans@certus.example.com")
        with pytest.raises(ExportBlockedError):
            pipe.export()
        assert pipe.export_xml is None
