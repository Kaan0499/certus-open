"""WS-5 tests: parser extensions (synonyms, unit conversion, Nachtrag,
bottom-up skeleton) — all additive modules beside the validated parser."""

from __future__ import annotations

from decimal import Decimal

import pytest

from domains.construction.parser_onlv.extensions.bottom_up import (
    CostComponent,
    estimate_bottom_up,
)
from domains.construction.parser_onlv.extensions.nachtrag import (
    LVPosition,
    diff_lv,
)
from domains.construction.parser_onlv.extensions.synonyms import expand
from domains.construction.parser_onlv.extensions.unit_conversion import (
    convert_price,
    convert_quantity,
    normalize_unit,
)


def test_synonym_expansion_is_additive_and_deterministic() -> None:
    """A group member gains the whole group; the original text is a prefix."""
    expanded = expand("Abbruchmaterial Bauschutt abfahren")
    assert expanded.startswith("Abbruchmaterial Bauschutt abfahren")
    for term in ("recycling-baustoff", "rueckbau", "demontage", "abtransport"):
        assert term in expanded
    assert expand("Abbruchmaterial Bauschutt abfahren") == expanded  # deterministic


def test_synonym_expansion_no_double_append() -> None:
    """Terms already in the text are not appended twice."""
    expanded = expand("Container und Mulde stellen")
    assert expanded.count("container") == 1


def test_synonym_expansion_noop_for_unknown_text() -> None:
    assert expand("Ganz andere Arbeiten") == "Ganz andere Arbeiten"


def test_unit_conversion_matrix() -> None:
    """Alias normalization + dimension-safe quantity/price conversion."""
    assert normalize_unit("cbm") == "m³"
    assert normalize_unit("lfm") == "lm"
    assert normalize_unit("Stk") == "Stk"
    assert convert_quantity("3", "t", "kg") == Decimal(3000)
    assert convert_quantity("3", "m³", "kg") is None  # dimension change: refuse
    assert convert_price("120", "t", "kg") == Decimal("0.12")


def test_nachtrag_diff_added_removed_changed() -> None:
    """Nachtrag delta: adds, removes and changes are reported separately."""
    base = [
        LVPosition(
            code="01.01.001",
            text="Bauschutt abfahren",
            unit="t",
            qty=Decimal(100),
            price=Decimal(80),
        ),
        LVPosition(
            code="01.01.002",
            text="Container stellen",
            unit="Stk",
            qty=Decimal(2),
            price=Decimal(250),
        ),
    ]
    nachtrag = [
        LVPosition(
            code="01.01.001",
            text="Bauschutt abfahren",
            unit="t",
            qty=Decimal(150),
            price=Decimal(80),
        ),
        LVPosition(
            code="01.02.001",
            text="Bodenaushub verladen",
            unit="t",
            qty=Decimal(50),
            price=Decimal(30),
        ),
    ]
    report = diff_lv(base, nachtrag)
    assert [p.code for p in report.added] == ["01.02.001"]
    assert [p.code for p in report.removed] == ["01.01.002"]
    assert len(report.changed) == 1
    base_pos, nach_pos = report.changed[0]
    assert base_pos.qty == Decimal(100) and nach_pos.qty == Decimal(150)
    assert report.has_changes is True


def test_nachtrag_no_changes() -> None:
    pos = [LVPosition(code="01.01.001", text="Bauschutt abfahren", unit="t")]
    report = diff_lv(pos, list(pos))
    assert report.has_changes is False
    assert report.added == [] and report.removed == [] and report.changed == []


def test_bottom_up_estimate() -> None:
    """Sum of qty*unit_cost with factor chain (defaults identity)."""
    estimate = estimate_bottom_up(
        [
            CostComponent(qty="10", unit_cost="25"),
            CostComponent(qty=2.5, unit_cost=40),
        ]
    )
    assert estimate == Decimal(350).quantize(Decimal("0.0001"))
    with_overhead = estimate_bottom_up(
        [CostComponent(qty="10", unit_cost="25")], overhead=1.1, margin=1.05
    )
    assert with_overhead == Decimal("288.75").quantize(Decimal("0.0001"))


def test_bottom_up_refuses_empty_components() -> None:
    """An estimate without components would be a guess — refused (P2)."""
    with pytest.raises(ValueError):
        estimate_bottom_up([])
