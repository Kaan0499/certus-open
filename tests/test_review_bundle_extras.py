"""Review-bundle helper tests: langtext transport + ungrounded pricing triple.

``GET /api/v1/tenders/{id}/review`` joins what the frozen ``PricedPosition``
contract cannot carry:

- ``positions_text``: position_number -> langtext, taken from the tender's
  parsed positions for every PRICED position with a non-empty langtext.
- UngroundedOffer rows: quantity/unit prefer the quote line's own restatement
  and fall back to the LV position's values (same position - LV data, never
  invented); ``total`` is ``unit_price x quantity`` (HALF_UP to the cent) and
  only set when a quantity exists.

These tests exercise the helpers directly on an in-memory pipeline snapshot so
the semantics are pinned without DB round-trips (the API surface tests pin the
wire shape).
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from app.api.main import _review_positions_text, _review_ungrounded_offers
from spec.contracts.priced import PricedLV, PricedPosition, PriceOrigin
from spec.contracts.supplier import QuoteLine, SupplierQuote
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    Position,
    StructuredTender,
)


def _pos(
    ordinal: str,
    *,
    langtext: str | None = None,
    unit: str = "m3",
    quantity: Decimal = Decimal("10.000"),
) -> Position:
    kwargs: dict = {
        "hauptgruppe": "01",
        "obergruppe": "01",
        "leistungsgruppe": "01",
        "unterleistungsgruppe": "01",
        "ordinal": ordinal,
        "kurztext": "Testarbeiten",
        "quantity": quantity,
        "unit": unit,
        "langtext": langtext,
        "lb_reference": "LB-HB 010",
    }
    kwargs = {k: v for k, v in kwargs.items() if v is not None or k == "langtext"}
    return Position(**kwargs)


def _tender(positions: list[Position]) -> StructuredTender:
    nodes: list[HierarchyNode] = []
    for pos in positions:
        for i in range(4):
            path = pos.group_path[: i + 1]
            if not any(n.path == path for n in nodes):
                nodes.append(
                    HierarchyNode(
                        level=HierarchyLevel(i + 1),
                        path=path,
                        bezeichnung=pos.kurztext if i == 3 else "/".join(path),
                    )
                )
    return StructuredTender(
        tender_id="tnd_test",
        title="Test Tender",
        source_document_id="test_src",
        hierarchy=Hierarchy(nodes=nodes),
        positions=positions,
    )


def _priced(tender: StructuredTender, priced_numbers: set[str]) -> PricedLV:
    return PricedLV(
        tender_id=tender.tender_id,
        source_document_id="test_src",
        positions=[
            PricedPosition(
                position_number=pos.position_number,
                kurztext=pos.kurztext,
                quantity=pos.quantity,
                unit=pos.unit,
                unit_price=Decimal("25.50"),
                origin=PriceOrigin.SUPPLIER_QUOTE,
                source_quote_id="qte_test",
                citation={"source_document_id": "test_src", "clause": "test"},
            )
            for pos in tender.positions
            if pos.position_number in priced_numbers
        ],
    )


def _quote(lines: list[QuoteLine]) -> SupplierQuote:
    return SupplierQuote(
        request_id="req_test",
        token="tok_" + "x" * 40,
        tender_id="tnd_test",
        package_id="pkg_test",
        supplier_id="sup_test",
        source_document_id="test_src",
        lines=lines,
    )


def _pipeline(tender: StructuredTender, priced: PricedLV, quotes: list[SupplierQuote]):
    return SimpleNamespace(tender=tender, priced_lv=priced, quotes=quotes)


# -- positions_text ---------------------------------------------------------------


class TestPositionsText:
    def test_priced_positions_with_langtext_map(self) -> None:
        tender = _tender(
            [
                _pos("01", langtext="Vollständige Langtextbeschreibung."),
                _pos("02", langtext=None),
                _pos("03", langtext="   "),  # blank -> skipped
            ]
        )
        priced = _priced(tender, {"01.01.01.01.01", "01.01.01.01.02", "01.01.01.01.03"})
        result = _review_positions_text(_pipeline(tender, priced, []))
        assert result == {
            "01.01.01.01.01": "Vollständige Langtextbeschreibung.",
        }

    def test_empty_when_no_priced_lv(self) -> None:
        tender = _tender([_pos("01", langtext="Langtext.")])
        result = _review_positions_text(_pipeline(tender, None, []))  # type: ignore[arg-type]
        assert result == {}


# -- ungrounded offers ------------------------------------------------------------


class TestUngroundedOffers:
    def test_quantity_unit_total_semantics(self) -> None:
        tender = _tender(
            [
                _pos("01", langtext=None, unit="m2", quantity=Decimal("20.000")),
                _pos("02", langtext=None, unit="m3", quantity=Decimal("10.000")),
                _pos("03", langtext=None, unit="Stk", quantity=Decimal("5.000")),
            ]
        )
        priced = _priced(tender, {"01.01.01.01.01", "01.01.01.01.02", "01.01.01.01.03"})
        quotes = [
            _quote(
                [
                    # Grounded line -> never surfaces as an offer.
                    QuoteLine(
                        position_number="01.01.01.01.03",
                        unit_price=Decimal("25.50"),
                        confidence=Decimal("0.9"),
                        citation={"source_document_id": "test_src", "clause": "L1"},
                    ),
                    # Own restatement wins.
                    QuoteLine(
                        position_number="01.01.01.01.01",
                        unit_price=Decimal("25.50"),
                        quantity=Decimal("5.000"),
                        unit="m2",
                        confidence=Decimal("0.9"),
                    ),
                    # No restatement -> LV position values (same position).
                    QuoteLine(
                        position_number="01.01.01.01.02",
                        unit_price=Decimal("12.50"),
                        confidence=Decimal("0.8"),
                    ),
                    # Unknown position, no restatement -> all None.
                    QuoteLine(
                        position_number="01.01.01.01.99",
                        unit_price=Decimal("99.00"),
                        confidence=Decimal("0.7"),
                    ),
                ]
            )
        ]
        rows = _review_ungrounded_offers(_pipeline(tender, priced, quotes))

        assert [r.position_number for r in rows] == [
            "01.01.01.01.01",
            "01.01.01.01.02",
            "01.01.01.01.99",
        ]
        own, lv_fallback, unknown = rows

        assert own.quantity == 5.0
        assert own.unit == "m2"
        assert own.total == 127.50  # 5.000 x 25.50, HALF_UP to the cent

        assert lv_fallback.quantity == 10.0
        assert lv_fallback.unit == "m3"
        assert lv_fallback.total == 125.00  # 10.000 x 12.50

        assert unknown.quantity is None
        assert unknown.unit is None
        assert unknown.total is None

    def test_half_up_to_the_cent(self) -> None:
        tender = _tender([_pos("01", langtext=None, unit="Stk", quantity=Decimal("1.020"))])
        priced = _priced(tender, {"01.01.01.01.01"})
        quotes = [
            _quote(
                [
                    QuoteLine(
                        position_number="01.01.01.01.01",
                        unit_price=Decimal("0.25"),
                        confidence=Decimal("0.9"),
                    )
                ]
            )
        ]
        [row] = _review_ungrounded_offers(_pipeline(tender, priced, quotes))
        # 1.020 x 0.25 = 0.255 -> HALF_UP to the cent = 0.26
        assert row.total == 0.26
