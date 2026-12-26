"""T01 real-world validation: the parser against the 5 REAL .onlv files.

Primary validation per the correction wave: the synthetic fixtures encoded the
same wrong grammar assumptions as the old parser, so real files are now the
authoritative test. Ground truth: datasets/onlv_samples/public/README.md
(real A2063: lowercase namespaced <onlv>, BOM, entwurfs-lv/ausschreibungs-lv,
gliederung-lg > lg-liste > lg > ulg-liste > ulg > positionen > grundtextnr).

Expected leaf-position counts come from the data-phase README / count script:
    theurl 216, bauder 903, knauf 788, metz 2377, domico 2182.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from domains.construction.parser_onlv import (
    ONLVContractEscalationError,
    RealA2063Scan,
    parse_onlv,
    scan_real_a2063,
)
from spec.contracts.tender import HierarchyLevel, ItemType

PUBLIC = Path(__file__).resolve().parent.parent / "datasets" / "onlv_samples" / "public"

REAL_FILES: dict[str, int] = {
    "abk/hb-022-abk-020-theurl-entwurf-1.onlv": 216,
    "abk/bauder_onlv_extracted/MUSTER-BAUDER ALLE ONLV.onlv": 903,
    "abk/knauf_extracted/hb-023_abk-023-knauf_a2063.onlv": 788,
    "abk/metz_extracted/ht-013_abk-eds-019-metz-connect_a2063.onlv": 2377,
    "lb_libraries/domico_extracted/hb-021_abk-017-domico_a2063.onlv": 2182,
}

REAL_PATHS = {rel: PUBLIC / rel for rel in REAL_FILES}


@pytest.mark.parametrize("rel,expected", sorted(REAL_FILES.items()))
def test_scan_reads_real_file_with_expected_position_count(rel, expected):
    """The grammar now matches reality: every real file reads structurally,
    with the exact leaf-position count the data phase measured."""
    scan = scan_real_a2063(REAL_PATHS[rel])
    assert isinstance(scan, RealA2063Scan)
    assert scan.position_count == expected


@pytest.mark.parametrize("rel", sorted(REAL_FILES))
def test_scan_reports_a2063_namespace_version(rel):
    scan = scan_real_a2063(REAL_PATHS[rel])
    assert scan.onlv_version is not None
    assert scan.onlv_version.startswith(("2021", "2015", "2009", "2011"))


@pytest.mark.parametrize("rel", sorted(REAL_FILES))
def test_scan_extracts_project_title(rel):
    scan = scan_real_a2063(REAL_PATHS[rel])
    assert scan.title, f"no title read from {rel}"


@pytest.mark.parametrize("rel", sorted(REAL_FILES))
def test_scan_currency_is_eur(rel):
    scan = scan_real_a2063(REAL_PATHS[rel])
    assert scan.currency == "EUR"


@pytest.mark.parametrize("rel", sorted(REAL_FILES))
def test_scan_stichwort_respects_60_char_cap(rel):
    """XSD text60: stichwort <= 60 chars, confirmed across 6,466 real values."""
    scan = scan_real_a2063(REAL_PATHS[rel])
    for pos in scan.positions:
        assert len(pos.stichwort) <= 60, f"stichwort {pos.stichwort[:40]!r} exceeds 60 chars"


@pytest.mark.parametrize("rel", sorted(REAL_FILES))
def test_scan_positions_carry_real_fields(rel):
    scan = scan_real_a2063(REAL_PATHS[rel])
    for pos in scan.positions[:50]:
        assert pos.lg_nr
        assert pos.ulg_nr
        assert pos.gtnr_nr
        assert pos.stichwort
        # einheit is optional in the real schema (general-description
        # positions carry none); when present it must fit UnitOfMeasure.
        assert pos.einheit == "" or len(pos.einheit) <= 4


@pytest.mark.parametrize("rel", sorted(REAL_FILES))
def test_scan_z_marker_is_herkunftskennzeichen(rel):
    """Real A2063 marks Z-Positionen via the herkunftskennzeichen element,
    NOT a number prefix (C2/C3 verification)."""
    scan = scan_real_a2063(REAL_PATHS[rel])
    seen = {p.herkunftskennzeichen for p in scan.positions}
    assert seen <= {None, "Z", "+"}


def test_real_files_do_not_raise_grammar_error_anymore():
    """Before the fix every real file raised ONLVSchemaError('expected root
    element <ONLV>'). Now the root is recognized — the parse either succeeds
    or escalates the frozen-contract conflict; it never dies on the grammar."""
    for rel in REAL_FILES:
        # contract conflict is not a grammar failure — suppression IS the check
        with contextlib.suppress(ONLVContractEscalationError):
            parse_onlv(REAL_PATHS[rel])


@pytest.mark.parametrize("rel", sorted(REAL_FILES))
def test_real_files_no_longer_escalate_on_alphanumeric_ulg(rel):
    """Orchestrator-approved widening (Task A): OenormCode is now the XSD's
    own [A-Z0-9]{2} keystring pattern, so real alphanumeric ULG codes (TA,
    B1, K1, M1...) import as-is. A real file may still escalate on OTHER
    frozen conflicts (absent lvmenge/einheit, Z-Position without langtext),
    but never for the ULG code itself."""
    try:
        parse_onlv(REAL_PATHS[rel])
    except ONLVContractEscalationError as exc:
        # ``try/except ... as exc`` binds the exception itself (no ``.value``;
        # that is pytest.raises' ExceptionInfo wrapper only).
        fields = {c["field"] for c in exc.conflicts}
        assert "Position.unterleistungsgruppe" not in fields, (
            f"{rel} still escalates on ULG after widening: {fields}"
        )


def test_knauf_imports_fully_with_alphanumeric_ulg():
    """Knauf escalated ONLY on alphanumeric ULG (K1..K9). With the widening
    it must import as-is: all 788 positions, no escalation."""
    rel = "abk/knauf_extracted/hb-023_abk-023-knauf_a2063.onlv"
    result = parse_onlv(REAL_PATHS[rel])
    assert len(result.tender.positions) == REAL_FILES[rel]
    codes = {p.unterleistungsgruppe for p in result.tender.positions}
    assert any(ch.isalpha() for code in codes for ch in code), (
        "expected alphanumeric ULG codes in knauf"
    )


def test_alphanumeric_ulg_codes_import_verbatim_not_coerced():
    """The widening maps the REAL code verbatim — never a made-up numeric
    identity (the FIX-1 fabrication rail)."""
    rel = "abk/knauf_extracted/hb-023_abk-023-knauf_a2063.onlv"
    result = parse_onlv(REAL_PATHS[rel])
    codes = {p.unterleistungsgruppe for p in result.tender.positions}
    assert "K1" in codes, f"real knauf ULG code K1 missing from {sorted(codes)[:8]}"
    for code in codes:
        # XSD keystring pattern: exactly two chars, uppercase alphanumeric.
        assert len(code) == 2 and code.isupper() and code.isalnum(), (
            f"code {code!r} is not a valid [A-Z0-9]{{2}} keystring"
        )


def test_theurl_now_parses_via_z_normalization():
    """theurl used to escalate on the frozen Z-langtext rule: every one of its
    216 positions is a Z-Position whose text lives in ``stichwort`` while the
    real ``<langtext><p>…</p>`` block form was misread as empty. The ingest
    normalization / adapter layer (N1) flattens the langtext blocks (and
    carries the present stichwort where langtext is absent) BEFORE the strict
    parser, so the file now parses fully with all 216 Z-Positionen mapped to
    the internal Z concept — no langtext fabricated."""
    rel = "abk/hb-022-abk-020-theurl-entwurf-1.onlv"
    result = parse_onlv(REAL_PATHS[rel])
    positions = result.tender.positions
    assert len(positions) == REAL_FILES[rel]
    assert all(p.is_z_position for p in positions), (
        "every theurl position is a Z-Position (herkunftskennzeichen=Z)"
    )
    assert all(p.kurztext for p in positions)
    assert all(p.langtext and p.langtext.strip() for p in positions), (
        "the frozen Z rule needs a non-blank langtext; the adapter carries "
        "the file's own text — it must never fabricate one"
    )


def test_escalation_message_names_the_frozen_contract():
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(REAL_PATHS["abk/metz_extracted/ht-013_abk-eds-019-metz-connect_a2063.onlv"])
    assert "frozen contract" in str(exc_info.value)
    assert "orchestrator" in str(exc_info.value)


# ---------------------------------------------------------------------------
# No-conflict path: a real-grammar file whose codes DO fit the frozen contract
# ---------------------------------------------------------------------------
# All five real files escalate (alphanumeric ULG). The success path — the code
# that builds the placeholder HG/OG hierarchy and map positions into the frozen
# contract — must still be exercised so the latent orphan-node class of bug
# (found by review) cannot silently return. These synthetic documents use the
# REAL A2063 grammar (namespaced <onlv>, entwurfs-lv, gliederung-lg, lg-liste,
# ulg-liste, grundtextnr) with numeric-only codes the contract accepts.

_NUMERIC_ULG_XML = """<?xml version="1.0" encoding="UTF-8"?>
<onlv xmlns="http://www.oenorm.at/schema/A2063/2021-03-01" version="2021-03-01" sprachcode="de">
  <metadaten>
    <programmsystem>TestWriter</programmsystem>
  </metadaten>
  <entwurfs-lv>
    <kenndaten>
      <vorhaben>Synthetic numeric-ULG test LV</vorhaben>
      <wkz>EUR</wkz>
    </kenndaten>
    <gliederung-lg>
      <lg-liste>
        <lg nr="01">
          <lg-eigenschaften>
            <ueberschrift>Baumeisterarbeiten</ueberschrift>
          </lg-eigenschaften>
          <ulg-liste>
            <ulg nr="01">
              <ulg-eigenschaften>
                <ueberschrift>Aushub</ueberschrift>
              </ulg-eigenschaften>
              <positionen>
                <grundtextnr nr="01">
                  <ungeteilteposition>
                    <pos-eigenschaften>
                      <stichwort>Baugrubenaushub</stichwort>
                      <einheit>m3</einheit>
                      <lvmenge>12.500</lvmenge>
                      <pzzv><normalposition/></pzzv>
                    </pos-eigenschaften>
                  </ungeteilteposition>
                </grundtextnr>
                <grundtextnr nr="02">
                  <folgeposition ftnr="A">
                    <pos-eigenschaften>
                      <stichwort>Zusatzaushub</stichwort>
                      <einheit>m3</einheit>
                      <lvmenge>3.000</lvmenge>
                      <pzzv><wahlposition/></pzzv>
                    </pos-eigenschaften>
                  </folgeposition>
                </grundtextnr>
              </positionen>
            </ulg>
          </ulg-liste>
        </lg>
      </lg-liste>
    </gliederung-lg>
  </entwurfs-lv>
</onlv>
"""


def test_real_grammar_numeric_ulg_parses_successfully():
    result = parse_onlv(_NUMERIC_ULG_XML, source_document_id="synth_numeric_ulg")
    tender = result.tender
    assert len(tender.positions) == 2


def test_no_conflict_path_declares_placeholder_hierarchy():
    """HG ('00',) and OG ('00','00') are declared so _check_tree's
    parent-ancestry invariant holds for every LG/ULG node below."""
    tender = parse_onlv(_NUMERIC_ULG_XML, source_document_id="synth_numeric_ulg").tender
    assert tender.hierarchy.contains(("00",))
    assert tender.hierarchy.contains(("00", "00"))
    assert tender.hierarchy.contains(("00", "00", "01"))
    assert tender.hierarchy.contains(("00", "00", "01", "01"))
    # every non-root node has a declared parent
    for node in tender.hierarchy.nodes:
        if node.level is HierarchyLevel.HAUPTGRUPPE:
            continue
        assert tender.hierarchy.contains(node.parent_path), node.dotted


def test_no_conflict_path_positions_hang_under_declared_ulg():
    tender = parse_onlv(_NUMERIC_ULG_XML, source_document_id="synth_numeric_ulg").tender
    for pos in tender.positions:
        assert tender.hierarchy.contains(pos.group_path)


def test_no_conflict_path_maps_fields_into_contract():
    tender = parse_onlv(_NUMERIC_ULG_XML, source_document_id="synth_numeric_ulg").tender
    p0, p1 = tender.positions
    assert p0.hauptgruppe == "00"
    assert p0.obergruppe == "00"
    assert p0.leistungsgruppe == "01"
    assert p0.unterleistungsgruppe == "01"
    assert p0.ordinal == "01"
    assert p0.kurztext == "Baugrubenaushub"
    assert p0.unit == "m3"
    assert p0.position_number == "00.00.01.01.01"
    # pzzv normalposition -> Grundposition; wahlposition -> Eventualposition
    assert p0.item_type is ItemType.GRUNDPOSITION
    assert p1.index == "A"
    assert p1.item_type is ItemType.EVENTUALPOSITION
    assert p1.position_number == "00.00.01.01.02A"


def test_no_conflict_path_round_trips_through_export():
    """The success path must feed the T09 exporter (export->parse round-trip)."""
    from domains.construction.export_onlv.exporter import export_onlv
    from domains.construction.parser_onlv import parse_onlv as parse_again

    tender = parse_onlv(_NUMERIC_ULG_XML, source_document_id="synth_numeric_ulg").tender
    exported = export_onlv(tender)
    reparsed = parse_again(exported)
    assert len(reparsed.tender.positions) == 2


_EMPTY_ULG_XML = _NUMERIC_ULG_XML.replace('<ulg nr="01">', '<ulg nr="">')


def test_empty_ulg_code_escalates_not_leaks_validation_error():
    """A missing nr attribute must escalate with evidence, not leak a raw
    pydantic ValidationError from Position(...)."""
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(_EMPTY_ULG_XML, source_document_id="synth_empty_ulg")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.unterleistungsgruppe" in fields


_EMPTY_GTNR_XML = _NUMERIC_ULG_XML.replace('<grundtextnr nr="01">', '<grundtextnr nr="">')


def test_empty_gtnr_code_escalates_not_leaks_validation_error():
    """A missing grundtextnr nr attribute escalates (Position.ordinal), not a
    raw pydantic ValidationError."""
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(_EMPTY_GTNR_XML, source_document_id="synth_empty_gtnr")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.ordinal" in fields


_EMPTY_LG_XML = _NUMERIC_ULG_XML.replace('<lg nr="01">', '<lg nr="">')


def test_empty_lg_code_escalates_not_leaks_validation_error():
    """A missing lg nr attribute escalates (Position.leistungsgruppe)."""
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(_EMPTY_LG_XML, source_document_id="synth_empty_lg")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.leistungsgruppe" in fields


# A ULG group with NO positions (legal in the real XSD) carrying an
# alphanumeric code: under the orchestrator-approved widening (Task A) the
# code "TA" is a valid [A-Z0-9]{2} keystring and imports as-is — the group is
# declared in the hierarchy even though it holds no positions. Written
# structurally (no string surgery) so the XML is always well-formed.
_POSITIONLESS_ALNUM_ULG_XML = """<?xml version="1.0" encoding="UTF-8"?>
<onlv xmlns="http://www.oenorm.at/schema/A2063/2021-03-01" version="2021-03-01" sprachcode="de">
  <metadaten>
    <programmsystem>TestWriter</programmsystem>
  </metadaten>
  <entwurfs-lv>
    <kenndaten>
      <vorhaben>Synthetic positionless-ULG test LV</vorhaben>
      <wkz>EUR</wkz>
    </kenndaten>
    <gliederung-lg>
      <lg-liste>
        <lg nr="01">
          <lg-eigenschaften>
            <ueberschrift>Baumeisterarbeiten</ueberschrift>
          </lg-eigenschaften>
          <ulg-liste>
            <ulg nr="01">
              <ulg-eigenschaften>
                <ueberschrift>Aushub</ueberschrift>
              </ulg-eigenschaften>
              <positionen>
                <grundtextnr nr="01">
                  <ungeteilteposition>
                    <pos-eigenschaften>
                      <stichwort>Baugrubenaushub</stichwort>
                      <einheit>m3</einheit>
                      <lvmenge>12.500</lvmenge>
                      <pzzv><normalposition/></pzzv>
                    </pos-eigenschaften>
                  </ungeteilteposition>
                </grundtextnr>
              </positionen>
            </ulg>
            <ulg nr="TA">
              <ulg-eigenschaften>
                <ueberschrift>Alphanumerische leere Gruppe</ueberschrift>
              </ulg-eigenschaften>
            </ulg>
          </ulg-liste>
        </lg>
      </lg-liste>
    </gliederung-lg>
  </entwurfs-lv>
</onlv>
"""


def test_positionless_group_with_alphanumeric_code_imports():
    """A positionless ULG (legal per XSD) with the alphanumeric code "TA" is
    now a valid OenormCode: it imports as-is, no escalation. The group node
    must be declared in the hierarchy even though it holds no positions."""
    result = parse_onlv(_POSITIONLESS_ALNUM_ULG_XML, source_document_id="synth_posless")
    assert result.tender.hierarchy.contains(("00", "00", "01", "TA"))
    assert result.tender.hierarchy.contains(("00", "00", "01", "01"))
    assert len(result.tender.positions) == 1


_EMPTY_ALNUM_ULG_XML = _POSITIONLESS_ALNUM_ULG_XML.replace('<ulg nr="TA">', '<ulg nr="">')


def test_positionless_group_with_empty_code_still_escalates():
    """The group-code check is NOT dead: an empty code is invalid under the
    widened [A-Z0-9]{2} pattern too, and a positionless ULG would otherwise
    bypass the position loop and leak a raw pydantic error."""
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(_EMPTY_ALNUM_ULG_XML, source_document_id="synth_posless_empty")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.unterleistungsgruppe" in fields


# The two fabrication-removal escalations: an absent <lvmenge> must never
# become a silent quantity 0.000, and an absent/oversized <einheit> must not
# leak a raw pydantic error. Both fixtures derive from the numeric-ULG
# document (which otherwise parses cleanly) so the escalation provably comes
# from the stripped element.
_NO_MENGE_XML = _NUMERIC_ULG_XML.replace("<lvmenge>12.500</lvmenge>", "")
_NO_EINHEIT_XML = _NUMERIC_ULG_XML.replace("<einheit>m3</einheit>", "")
_OVERSIZED_EINHEIT_XML = _NUMERIC_ULG_XML.replace(
    "<einheit>m3</einheit>", "<einheit>STUNDE</einheit>"
)


def test_absent_lvmenge_escalates_not_fabricates_zero_quantity():
    """A position that states no lvmenge must escalate (Position.quantity,
    observed '<empty>') — silently mapping to 0.000 would fabricate data."""
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(_NO_MENGE_XML, source_document_id="synth_no_menge")
    entries = [c for c in exc_info.value.conflicts if c["field"] == "Position.quantity"]
    assert entries
    assert entries[0]["observed"] == "<empty>"


def test_absent_einheit_escalates():
    """Empty einheit is legal in the real XSD but cannot map into the frozen
    UnitOfMeasure (min 1 char) — must escalate, not leak a ValidationError."""
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(_NO_EINHEIT_XML, source_document_id="synth_no_einheit")
    fields = {c["field"] for c in exc_info.value.conflicts}
    assert "Position.unit" in fields


def test_oversized_einheit_escalates():
    """A >4-char einheit (real data contradicts the frozen 4-char cap) must
    escalate with evidence, not leak a raw ValidationError."""
    with pytest.raises(ONLVContractEscalationError) as exc_info:
        parse_onlv(_OVERSIZED_EINHEIT_XML, source_document_id="synth_long_unit")
    entries = [c for c in exc_info.value.conflicts if c["field"] == "Position.unit"]
    assert entries
    assert entries[0]["observed"] == "STUNDE"


def test_scan_keeps_raw_values_for_escalation():
    """The scan is the ground-truth reading path: it must keep raw values
    (absent lvmenge/einheit stay '', not defaulted) so the mapping phase can
    escalate instead of fabricating."""
    scan = scan_real_a2063(_NO_MENGE_XML, source_document_id="synth_raw_scan")
    assert scan.positions
    assert any(p.lvmenge == "" for p in scan.positions)

    scan_einheit = scan_real_a2063(_NO_EINHEIT_XML, source_document_id="synth_raw_scan_2")
    assert any(p.einheit == "" for p in scan_einheit.positions)
