"""Wave 2b — bottom-up calculation check (``check_bottom_up``) tests.

DB-free: the unpriced path uses a synthetic inline ONLV document parsed by
the real parser; the priced paths use small duck-typed documents (the frozen
ingestion contract carries no price fields).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from domains.construction.parser_onlv import (
    ArithmeticFinding,
    check_bottom_up,
    parse_onlv,
)
from spec.contracts.tender import StructuredTender

# ---------------------------------------------------------------------------
# Synthetic unpriced LV (mirrors the real multi_level.onlv structure)
# ---------------------------------------------------------------------------

_ONLV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ONLV version="A2063" sprachcode="de">
  <Kopf><Bezeichnung>Bottom-up Testprojekt</Bezeichnung></Kopf>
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
                      <Kurztext>Aushub Maschinell</Kurztext>
                      <Menge>250,000</Menge>
                      <Einheit>m3</Einheit>
                    </Position>
                    <Position Nr="02" Positionsart="Grundposition">
                      <Kurztext>Bodenwechsel</Kurztext>
                      <Menge>100,000</Menge>
                      <Einheit>m2</Einheit>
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
</ONLV>"""


# ---------------------------------------------------------------------------
# Duck-typed priced document (the frozen contract has no price fields yet)
# ---------------------------------------------------------------------------


@dataclass
class _PricedPos:
    hauptgruppe: str = "01"
    obergruppe: str = "01"
    leistungsgruppe: str = "01"
    unterleistungsgruppe: str = "01"
    ordinal: str = "01"
    quantity: Decimal = Decimal("1.000")
    unit: str = "m3"
    unit_price: Decimal | None = None
    total: Decimal | None = None

    @property
    def group_path(self) -> tuple[str, str, str, str]:
        return (self.hauptgruppe, self.obergruppe, self.leistungsgruppe, self.unterleistungsgruppe)

    @property
    def position_number(self) -> str:
        return ".".join(self.group_path) + "." + self.ordinal


@dataclass
class _Node:
    path: tuple[str, ...]
    total: Decimal | None = None

    @property
    def dotted(self) -> str:
        return ".".join(self.path)


@dataclass
class _Hierarchy:
    nodes: list[_Node] = field(default_factory=list)


@dataclass
class _PricedDoc:
    positions: list[_PricedPos] = field(default_factory=list)
    hierarchy: _Hierarchy = field(default_factory=_Hierarchy)


def _doc(
    positions: list[_PricedPos] | None = None,
    nodes: list[_Node] | None = None,
) -> _PricedDoc:
    return _PricedDoc(
        positions=positions if positions is not None else [],
        hierarchy=_Hierarchy(nodes=nodes if nodes is not None else []),
    )


# ---------------------------------------------------------------------------
# 1. Consistent documents
# ---------------------------------------------------------------------------


class TestConsistent:
    def test_consistent_unpriced_parsed_lv_no_findings(self):
        tender: StructuredTender = parse_onlv(_ONLV_XML, source_document_id="bu-test").tender
        result = check_bottom_up(tender)
        assert result == []
        assert result.mode == "quantities"

    def test_consistent_priced_lv_no_findings(self):
        doc = _doc(
            positions=[
                _PricedPos(ordinal="01", quantity=Decimal("1.000"), unit_price=Decimal("50.00")),
                _PricedPos(ordinal="02", quantity=Decimal("1.000"), unit_price=Decimal("50.00")),
            ],
            nodes=[_Node(path=("01", "01", "01", "01"), total=Decimal("100.00"))],
        )
        result = check_bottom_up(doc)
        assert result == []
        assert result.mode == "priced"


# ---------------------------------------------------------------------------
# 2. Deviations
# ---------------------------------------------------------------------------


class TestDeviation:
    def test_parent_deviation_5_percent_single_finding(self):
        doc = _doc(
            positions=[
                _PricedPos(ordinal="01", quantity=Decimal("1.000"), unit_price=Decimal("50.00")),
                _PricedPos(ordinal="02", quantity=Decimal("1.000"), unit_price=Decimal("50.00")),
            ],
            nodes=[_Node(path=("01", "01", "01", "01"), total=Decimal("105.00"))],
        )
        findings = check_bottom_up(doc)
        assert len(findings) == 1
        finding = findings[0]
        assert isinstance(finding, ArithmeticFinding)
        assert finding.node_key == "01.01.01.01"
        assert finding.expected == Decimal("100.00")
        assert finding.actual == Decimal("105.00")
        assert finding.delta == Decimal("5.00")
        assert finding.mode == "priced"
        assert "Abweichung" in finding.message
        assert "105.00" in finding.message and "100.00" in finding.message

    def test_position_total_must_equal_qty_times_unit_price(self):
        doc = _doc(
            positions=[
                _PricedPos(
                    quantity=Decimal("2.000"), unit_price=Decimal("10.00"), total=Decimal("25.00")
                ),
            ]
        )
        findings = check_bottom_up(doc)
        assert len(findings) == 1
        assert findings[0].node_key == "01.01.01.01.01"
        assert findings[0].expected == Decimal("20.00")
        assert findings[0].actual == Decimal("25.00")


# ---------------------------------------------------------------------------
# 3. Tolerance boundary
# ---------------------------------------------------------------------------


class TestTolerance:
    def _doc_with_node_total(self, node_total: Decimal) -> _PricedDoc:
        return _doc(
            positions=[
                _PricedPos(ordinal="01", quantity=Decimal("1.000"), unit_price=Decimal("50.00")),
                _PricedPos(ordinal="02", quantity=Decimal("1.000"), unit_price=Decimal("50.00")),
            ],
            nodes=[_Node(path=("01", "01", "01", "01"), total=node_total)],
        )

    def test_deviation_exactly_at_tolerance_is_no_finding(self):
        # 0.5 % of 100 = 0.5 — deviation exactly at the default tolerance.
        assert check_bottom_up(self._doc_with_node_total(Decimal("100.50"))) == []

    def test_deviation_above_tolerance_is_a_finding(self):
        findings = check_bottom_up(self._doc_with_node_total(Decimal("100.60")))
        assert len(findings) == 1
        assert findings[0].actual == Decimal("100.60")

    def test_custom_tighter_tolerance_flags_boundary_case(self):
        findings = check_bottom_up(self._doc_with_node_total(Decimal("100.50")), tolerance=0.001)
        assert len(findings) == 1


# ---------------------------------------------------------------------------
# 4. Degenerate input
# ---------------------------------------------------------------------------


class TestDegenerate:
    def test_none_object_and_empty_do_not_crash(self):
        assert check_bottom_up(None) == []  # type: ignore[arg-type]
        assert check_bottom_up(object()) == []
        assert check_bottom_up(_doc()) == []
        assert check_bottom_up(None).mode == "quantities"  # type: ignore[arg-type]

    def test_node_without_checkable_positions_is_silent(self):
        doc = _doc(
            positions=[
                _PricedPos(ordinal="01", quantity=Decimal("1.000"), unit_price=None, total=None),
            ],
            nodes=[_Node(path=("01", "01", "01", "01"), total=Decimal("99.00"))],
        )
        # The position states neither price nor total — nothing is checkable,
        # so the node sum is never fabricated.
        assert check_bottom_up(doc) == []

    def test_missing_hierarchy_is_silent(self):
        doc = _doc(positions=[_PricedPos(quantity=Decimal("3.000"), unit_price=Decimal("10.00"))])
        assert check_bottom_up(doc) == []
        assert check_bottom_up(doc).mode == "priced"
