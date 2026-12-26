"""P0 unit-correctness chain: real-data regression against the committed
eVergabe tender.

The real public GAEB fixture
``datasets/onlv_samples/public/gaeb/evergabe-3423066-Leistungsverzeichnis.X83``
(110 positions) mixes ASCII and superscript spellings of the same units
(m2/m², m3/m³) and carries the Stück/Pauschal abbreviations a hand-rolled
matcher would miss ("St" 44x, "Psch"/"psch" 27x, "Std" 2x). These tests pin:

* every unit spelling the real tender uses is known to the canonical
  matcher-side registry (units.py) — except the documented GAEB day unit
  "d" (deliberately excluded, see units.py design rules);
* every parsed position's mapped unit (adapter ``_map_unit``) normalizes to
  a known canonical unit, unifying the mixed spellings;
* the full contract parse still escalates fail-loud for its REAL reason
  (outline texts longer than the frozen 60-char Kurztext) — unit
  canonicalization never fabricates or drops a position.

DB-free: reads the committed fixture, no database, no model call.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from domains.construction.parser_onlv.adapter_gaeb import (
    _collect_gaeb_xml_doc,
    _map_unit,
)
from domains.construction.parser_onlv.errors import ONLVContractEscalationError
from domains.construction.parser_onlv.gaeb_adapter import parse_with_fallback
from domains.construction.parser_onlv.secure_xml import fromstring_secure
from domains.construction.parser_onlv.units import (
    UNIT_REGISTRY,
    normalize_unit,
)

ROOT = Path(__file__).resolve().parent.parent
EVERGABE = (
    ROOT
    / "datasets"
    / "onlv_samples"
    / "public"
    / "gaeb"
    / "evergabe-3423066-Leistungsverzeichnis.X83"
)


@pytest.fixture(scope="module")
def doc():
    """The real tender walked through the DA-XML dialect parser (raw items)."""
    root = fromstring_secure(EVERGABE.read_text(encoding="utf-8"))
    return _collect_gaeb_xml_doc(root, "evergabe-3423066")


@pytest.fixture(scope="module")
def mapped_units(doc) -> Counter:
    """Canonical spelling per parsed position, post-alias-canonicalization."""
    return Counter(_map_unit(item.unit_src)[0] for item in doc.items)


class TestRealEvergabeUnitChain:
    def test_fixture_present_and_parsed(self, doc) -> None:
        assert EVERGABE.is_file()
        assert len(doc.items) >= 100  # the real tender carries 110 positions
        assert not doc.structural_conflicts

    def test_every_position_unit_normalizes_to_canonical(self, doc) -> None:
        """Every parsed position's mapped unit (adapter _map_unit output)
        normalizes to a known canonical unit — except the GAEB day unit
        "d", the documented deliberate exclusion (a working day has no SI
        hour factor, so the registry never guesses; it passes through
        verbatim and the downstream D7 veto flags it for the human)."""
        for item in doc.items:
            mapped, conflict = _map_unit(item.unit_src)
            assert conflict is None, (item.unit_src, conflict)
            if item.unit_src == "d":
                assert mapped == "d"  # unknown stays verbatim, never guessed
                continue
            assert normalize_unit(mapped) in UNIT_REGISTRY, (item.unit_src, mapped)

    def test_mixed_spellings_unify(self, doc, mapped_units) -> None:
        """The real file mixes m2/m² and m3/m³ — after mapping, each position
        carries exactly one canonical spelling per unit."""
        raw = {item.unit_src for item in doc.items}
        assert {"m2", "m²", "m3", "m³"} <= raw  # the mixed spellings exist
        assert mapped_units["m²"] >= 9  # m2(8) + m²(1) unified
        assert mapped_units["m³"] >= 21  # m3(19) + m³(2) unified
        assert mapped_units["Stk"] >= 44  # St -> Stk
        assert mapped_units["PA"] >= 27  # Psch + psch -> PA
        assert mapped_units["h"] >= 2  # Std -> h

    def test_real_spellings_known_except_documented_day_unit(self, doc) -> None:
        """Every distinct spelling of the real file is known to the registry
        except the GAEB day unit "d" (Tag exclusion: a working day has no SI
        hour factor — never guessed into the registry)."""
        unknown = {u for u in {item.unit_src for item in doc.items} if normalize_unit(u) is None}
        assert unknown == {"d"}

    def test_full_parse_still_escalates_for_kurztext_not_units(self) -> None:
        """The frozen-contract parse of the real tender escalates fail-loud
        for its REAL reason: outline texts longer than the 60-char Kurztext.
        Unit canonicalization must not fabricate or drop positions (the
        dialect-level walk still sees every item)."""
        with pytest.raises(ONLVContractEscalationError) as excinfo:
            parse_with_fallback(
                EVERGABE.read_text(encoding="utf-8"),
                source_document_id="evergabe-3423066",
            )
        reasons = str(excinfo.value)
        assert "kurztext" in reasons
        assert "Position.unit" not in reasons
