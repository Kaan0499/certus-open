"""Regression tests for the deterministic contingent-position flag (P1)."""

from __future__ import annotations

from domains.construction.trust.contingent import (
    ContingentFlag,
    flag_contingent_positions,
    is_contingent,
)
from spec.contracts.tender import ItemType, Position, StructuredTender

# Invented surcharge text of the kind that must be flagged as contingent.
_CONTINGENT_LANGTEXT = (
    "Zulage für die Entsorgung kontaminierter Baustoffe – diese Position wird "
    "nur bei positivem Labornachweis der Probennahme gesondert abgerechnet."
)


def _make_position(kurztext: str, langtext: str | None = None, **kw) -> Position:
    base = {
        "hauptgruppe": "01",
        "obergruppe": "02",
        "leistungsgruppe": "03",
        "unterleistungsgruppe": "04",
        "ordinal": kw.pop("ordinal", "11"),
        "kurztext": kurztext,
        "quantity": "1.000",
        "unit": "STK",
        "item_type": kw.pop("item_type", ItemType.GRUNDPOSITION),
    }
    base.update(kw)
    return Position(**base, langtext=langtext)


# ---------------------------------------------------------------------------
# is_contingent unit tests
# ---------------------------------------------------------------------------


def test_is_contingent_surcharge_text():
    text = _CONTINGENT_LANGTEXT
    is_cont, marker, snippet = is_contingent(text)
    assert is_cont is True
    assert marker is not None
    assert snippet is not None and len(snippet) > 0


def test_is_contingent_synthetic_zulage():
    is_cont, marker, _snippet = is_contingent("Zulage bei positivem Labornachweis")
    assert is_cont is True
    assert marker == "zulage"


def test_is_contingent_negative_normal_position():
    is_cont, _, _ = is_contingent("Baustelle einrichten und räumen")
    assert is_cont is False


def test_is_contingent_weak_only_does_not_trigger():
    is_cont, _, _ = is_contingent("Wenn die Baustelle eingerichtet ist, beginnen die Arbeiten")
    assert is_cont is False


def test_is_contingent_weak_plus_cue_triggers():
    is_cont, marker, _ = is_contingent("wenn ein Labornachweis vorliegt")
    assert is_cont is True
    # Either the weak marker or the primary cue may be reported; both flag.
    assert marker in ("wenn", "nachweis", "labornachweis", "labor")


# ---------------------------------------------------------------------------
# flag_contingent_positions over a real StructuredTender
# ---------------------------------------------------------------------------


def _build_tender() -> StructuredTender:
    surcharge_text = _CONTINGENT_LANGTEXT
    positions = [
        # contingent: contamination Zulage (2.1.11 reference)
        _make_position("Zulage Entsorgung kontaminiert", langtext=surcharge_text, ordinal="11"),
        # contingent: synthetic Zulage phrase
        _make_position("Zulage bei positivem Labornachweis", ordinal="12"),
        # negative: normal Grundposition
        _make_position("Baustelle einrichten und räumen", ordinal="13"),
        # edge: weak marker only, no cue -> NOT contingent
        _make_position("Wenn die Baustelle eingerichtet ist, beginnen die Arbeiten", ordinal="14"),
        # edge: weak + cue -> contingent
        _make_position("Leistung ausführen wenn ein Labornachweis vorliegt", ordinal="15"),
    ]
    return StructuredTender(
        title="Regression LV",
        source_document_id="src_regression",
        positions=positions,
    )


def test_flag_contingent_positions_counts():
    tender = _build_tender()
    flags = flag_contingent_positions(tender)
    assert len(flags) == 3
    assert all(isinstance(f, ContingentFlag) for f in flags)
    paths = {f.position_path for f in flags}
    assert "01.02.03.04.11" in paths
    assert "01.02.03.04.12" in paths
    assert "01.02.03.04.15" in paths
    assert "01.02.03.04.13" not in paths
    assert "01.02.03.04.14" not in paths


def test_flag_uses_index_in_path():
    tender = StructuredTender(
        title="Idx",
        source_document_id="src_idx",
        positions=[
            _make_position(
                "Zulage bei positivem Labornachweis",
                ordinal="11",
                index="A",
            )
        ],
    )
    flags = flag_contingent_positions(tender)
    assert len(flags) == 1
    assert flags[0].position_path == "01.02.03.04.11A"
