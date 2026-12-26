"""T08: Export-time verification for the orchestrator's export path.

Runs AFTER T09 serializes the .ONLV but BEFORE the pipeline records EXPORTED:

1. Re-parse the exported XML with the T01 parser.
2. ``compare_round_trip(source, reparsed)`` -> structural R8 KO violations.
3. Price survival: read ``<Einheitspreis>`` back from the raw exported XML
   and compare unit_price and line_total against the PricedLV to the cent
   (the StructuredTender is the unpriced contract type; prices only exist
   in the XML and the PricedLV).

Returns one flat list of KO violations (all code ``ROUNDTRIP_PARSE`` in
``RuleDomain.ROUNDTRIP``). The orchestrator owns the ComplianceReport
(subject_type="onlv_export") and the ``assert_exportable()`` gate; this
module never writes anything.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal

from spec.contracts.compliance import RuleDomain, Severity, Violation
from spec.contracts.priced import PricedLV, line_total
from spec.contracts.tender import StructuredTender

R8 = "ROUNDTRIP_PARSE"

_Z_MARKERS = ("1", "true", "True", "TRUE")


def verify_export(
    xml: str,
    source_tender: StructuredTender,
    priced_lv: PricedLV | None = None,
) -> list[Violation]:
    """Verify an exported .ONLV: re-parse, compare, and check price survival.

    Args:
        xml: The exported ONLV XML (T09 output), already serialized.
        source_tender: The StructuredTender T09 serialized from.
        priced_lv: The PricedLV whose prices must survive to the cent.

    Returns:
        KO violations (code ``ROUNDTRIP_PARSE``). Empty when the exported
        file is structurally equivalent and every price survived.

    Raises:
        Never raises: an exported file that cannot be re-parsed at all is
        itself a KO violation (observed=the parser error,
        expected="reparseable .ONLV"), never a hard failure — the caller
        always gets a verdict and an audit trail.
    """
    from domains.construction.compliance import compare_round_trip
    from domains.construction.parser_onlv import parse_onlv

    try:
        reparsed = parse_onlv(xml, source_document_id=source_tender.source_document_id).tender
    except Exception as exc:  # noqa: BLE001 - any reparse failure is a KO
        return [
            Violation(
                code=R8,
                severity=Severity.KO,
                domain=RuleDomain.ROUNDTRIP,
                message=f"exported XML cannot be re-parsed: {exc}",
                rule_reference="PRD rule 15 (round-trip or fail); dag.yaml T08",
                observed=str(exc),
                expected="reparseable .ONLV",
                remediation=(
                    "fix the exporter or the corrupted output; the file is "
                    "discarded and never reported as exported"
                ),
            )
        ]
    violations = compare_round_trip(source_tender, reparsed)
    if priced_lv is not None:
        violations.extend(_price_survival(xml, reparsed, priced_lv))
    return violations


# ---------------------------------------------------------------------------
# Price survival (raw XML read: StructuredTender carries no prices)
# ---------------------------------------------------------------------------


def _price_survival(
    xml: str,
    reparsed: StructuredTender,
    priced_lv: PricedLV,
) -> list[Violation]:
    """Every PricedLV price must survive into the exported XML to the cent."""
    violations: list[Violation] = []
    # Re-parsing Certus' OWN just-exported document for verification.
    root = ET.fromstring(xml)  # nosec B314 - self-produced export, not attacker input
    parent: dict[ET.Element, ET.Element] = {child: node for node in root.iter() for child in node}

    xml_prices: dict[str, Decimal] = {}
    for pos_el in root.iter("Position"):
        number = _position_number_of(pos_el, parent)
        ep = pos_el.find("Einheitspreis")
        if ep is None:
            continue
        raw = ep.text.strip() if ep.text else ""
        if not raw:
            violations.append(
                _price_violation(
                    number,
                    observed="<Einheitspreis> empty in exported XML",
                    expected="a 2dp unit price",
                )
            )
            continue
        try:
            xml_prices[number] = Decimal(raw.replace(",", "."))
        except Exception:  # noqa: BLE001 - any unparseable price is a KO
            violations.append(
                _price_violation(
                    number,
                    observed=f"<Einheitspreis>={raw!r}",
                    expected="a parseable 2dp unit price",
                )
            )

    # 1. Every priced position must carry its price in the exported XML.
    for pp in priced_lv.positions:
        if pp.position_number not in xml_prices:
            violations.append(
                _price_violation(
                    pp.position_number,
                    observed="no <Einheitspreis> in exported XML",
                    expected=str(pp.unit_price),
                )
            )

    # 2. No price may appear for a position the PricedLV does not price.
    for number in sorted(set(xml_prices) - {p.position_number for p in priced_lv.positions}):
        violations.append(
            _price_violation(
                number,
                observed=f"<Einheitspreis>={xml_prices[number]}",
                expected="no <Einheitspreis> (position is not in the PricedLV)",
            )
        )

    # 3. To the cent: unit price and Positionspreis must both survive.
    reparsed_quantities = {p.position_number: p.quantity for p in reparsed.positions}
    for pp in priced_lv.positions:
        number = pp.position_number
        parsed = xml_prices.get(number)
        if parsed is None:
            continue
        if parsed != pp.unit_price:
            violations.append(
                _price_violation(
                    number,
                    observed=str(parsed),
                    expected=str(pp.unit_price),
                )
            )
        reparsed_qty = reparsed_quantities.get(number)
        if reparsed_qty is not None:
            observed_total = line_total(reparsed_qty, parsed)
            if observed_total != pp.total_price:
                violations.append(
                    _price_violation(
                        number,
                        field_path=f"positions[{number}].total_price",
                        observed=str(observed_total),
                        expected=str(pp.total_price),
                    )
                )

    return violations


def _price_violation(
    position_number: str,
    *,
    observed: str,
    expected: str,
    field_path: str = "unit_price",
) -> Violation:
    return Violation(
        code=R8,
        severity=Severity.KO,
        domain=RuleDomain.ROUNDTRIP,
        message=(
            f"Price on {position_number} does not survive the export round-trip ({field_path})"
        ),
        position_number=position_number,
        field_path=f"positions[{position_number}].{field_path}",
        rule_reference="PRD rule 15 (round-trip or fail); dag.yaml T08; "
        "domains/construction/compliance/DESIGN.md section 6",
        observed=observed,
        expected=expected,
        remediation=(
            "fix the exporter or the corrupted file; a round-trip mismatch discards the output"
        ),
    )


def _position_number_of(el: ET.Element, parent: dict[ET.Element, ET.Element]) -> str:
    """Reconstruct the canonical position number from the XML ancestry.

    Matches the T01 parser's contract: ``Z``-prefix when ``ZPos`` is set,
    dotted group path + ordinal, optional ``Idx`` suffix.
    """
    path: list[str] = []
    node = el
    while node is not None:
        tag = node.tag
        if tag == "Position" or tag in (
            "Hauptgruppe",
            "Obergruppe",
            "Leistungsgruppe",
            "Unterleistungsgruppe",
        ):
            path.append(node.get("Nr", ""))
        parent_node = parent.get(node)
        if parent_node is None:
            break
        node = parent_node
    path.reverse()
    index = el.get("Idx", "").strip()
    number = ".".join(path) + index
    if el.get("ZPos", "").strip() in _Z_MARKERS:
        number = f"Z{number}"
    return number
