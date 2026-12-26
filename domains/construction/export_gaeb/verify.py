"""T08 sibling: export-time verification for the GAEB DA86 export path.

Mirrors ``domains/construction/export_onlv/verify.py`` with DA86 semantics:
the output cannot be re-parsed with the T01 ONLV parser, so the round-trip
predicate is replaced by

1. well-formedness + DA86 shape (root namespace, Award, DP=86, Itemlist),
2. price survival: every PricedLV price must survive into the exported XML
   to the cent (``UP`` = unit price, ``IT`` = Positionspreis) and no price
   may appear for a position the PricedLV does not price.

Item <-> position correspondence is by EXPORT ORDER: exporter and verifier
share the one canonical enumeration (``exporter.walk_ulgs``), so the pairing
cannot drift between the two modules.

Returns one flat list of KO violations (code ``GAEB_ROUNDTRIP``, domain
``ROUNDTRIP``). This module never writes anything.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

from spec.contracts.compliance import RuleDomain, Severity, Violation
from spec.contracts.priced import PricedLV, PricedPosition, line_total
from spec.contracts.tender import Position, StructuredTender

from .exporter import GAEB_NS, walk_ulgs

GAEB_ROUNDTRIP = "GAEB_ROUNDTRIP"


def _local(tag: str) -> str:
    """Local name of a (possibly namespace-expanded) element tag.

    The exported document declares its namespace via the literal ``xmlns``
    attribute (real-world DA86 shape), so a RE-PARSED tree expands every
    child tag to ``{ns}name`` — matching by local name is the dialect-agnostic
    comparison (same approach as parser_onlv.adapter_gaeb).
    """
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def verify_export(
    xml: str,
    source_tender: StructuredTender,
    priced_lv: PricedLV | None = None,
) -> list[Violation]:
    """Verify an exported DA86 XML: shape check and price survival.

    Args:
        xml: The exported GAEB DA86 XML (export_gaeb output).
        source_tender: The StructuredTender export_gaeb serialized from.
        priced_lv: The PricedLV whose prices must survive to the cent.

    Returns:
        KO violations (code ``GAEB_ROUNDTRIP``). Empty when the exported
        file is structurally equivalent and every price survived.

    Raises:
        Never raises: an exported file that cannot be re-parsed at all is
        itself a KO violation (observed=the parser error,
        expected="well-formed DA86 XML"), never a hard failure - the caller
        always gets a verdict and an audit trail.
    """
    try:
        root = ET.fromstring(xml)  # nosec B314 - self-produced export, not attacker input
    except Exception as exc:  # noqa: BLE001 - any reparse failure is a KO
        return [
            _violation(
                observed=str(exc),
                expected="well-formed DA86 XML",
                message=f"exported XML cannot be re-parsed: {exc}",
            )
        ]
    violations = _shape_violations(root)
    if priced_lv is not None:
        violations.extend(_price_survival(root, source_tender, priced_lv))
    return violations


# ---------------------------------------------------------------------------
# DA86 shape
# ---------------------------------------------------------------------------


def _shape_violations(root: ET.Element) -> list[Violation]:
    """The structural minimum a DA86 award document must carry."""
    violations: list[Violation] = []
    if root.tag != f"{{{GAEB_NS}}}GAEB":
        violations.append(
            _violation(
                observed=root.tag,
                expected=f"root element {{{GAEB_NS}}}GAEB",
                message="exported XML is not a DA86 GAEB document",
            )
        )
        return violations
    award = next((c for c in root if _local(c.tag) == "Award"), None)
    if award is None:
        violations.append(
            _violation(
                observed="no <Award>",
                expected="an <Award> container",
                message="exported DA86 XML carries no Award element",
            )
        )
        return violations
    dp = next((c for c in award if _local(c.tag) == "DP"), None)
    if dp is None or (dp.text or "").strip() != "86":
        violations.append(
            _violation(
                observed=(dp.text or "<missing>") if dp is not None else "<missing>",
                expected="DP 86",
                message="exported DA86 XML does not declare the DA86 phase (DP)",
            )
        )
    return violations


# ---------------------------------------------------------------------------
# Price survival (mirrors export_onlv/verify._price_survival)
# ---------------------------------------------------------------------------


def _price_survival(
    root: ET.Element,
    source_tender: StructuredTender,
    priced_lv: PricedLV,
) -> list[Violation]:
    """Every PricedLV price must survive into the exported XML to the cent."""
    violations: list[Violation] = []
    items = [el for el in root.iter() if _local(el.tag) == "Item"]
    expected = [pos for _chain, positions in walk_ulgs(source_tender) for pos in positions]

    if len(items) != len(expected):
        violations.append(
            _violation(
                observed=f"{len(items)} <Item> elements",
                expected=f"{len(expected)} <Item> elements (one per position)",
                message="exported DA86 XML does not carry exactly one item per position",
            )
        )
        return violations

    priced = {pp.position_number: pp for pp in priced_lv.positions}
    for pos, item in zip(expected, items, strict=True):
        pp = priced.get(pos.position_number)
        up = next((c for c in item if _local(c.tag) == "UP"), None)
        if pp is None:
            if up is not None:
                violations.append(
                    _violation(
                        position_number=pos.position_number,
                        observed=f"<UP>={(up.text or '').strip()!r}",
                        expected="no <UP> (position is not in the PricedLV)",
                    )
                )
            continue
        if up is None or not (up.text or "").strip():
            violations.append(
                _violation(
                    position_number=pos.position_number,
                    observed="no <UP> in exported XML" if up is None else "<UP> empty",
                    expected=str(pp.unit_price),
                )
            )
            continue
        try:
            observed_price = Decimal((up.text or "").strip().replace(",", "."))
        except InvalidOperation:
            violations.append(
                _violation(
                    position_number=pos.position_number,
                    observed=f"<UP>={(up.text or '').strip()!r}",
                    expected="a parseable 2dp unit price",
                )
            )
            continue
        if observed_price != pp.unit_price:
            violations.append(
                _violation(
                    position_number=pos.position_number,
                    observed=str(observed_price),
                    expected=str(pp.unit_price),
                )
            )
        violations.extend(_line_total_check(pos, pp, item))

    # Every priced position must be represented in the exported XML.
    exported_numbers = {pos.position_number for pos in expected}
    for number in sorted(set(priced) - exported_numbers):
        violations.append(
            _violation(
                position_number=number,
                observed="position missing from exported XML",
                expected=str(priced[number].unit_price),
            )
        )
    return violations


def _line_total_check(
    pos: Position,
    pp: PricedPosition,
    item: ET.Element,
) -> list[Violation]:
    """The Positionspreis (IT) must equal quantity x EP to the cent."""
    it = next((c for c in item if _local(c.tag) == "IT"), None)
    if it is None or not (it.text or "").strip():
        return [
            _violation(
                position_number=pos.position_number,
                field_path="total_price",
                observed="no <IT> in exported XML",
                expected=str(pp.total_price),
            )
        ]
    try:
        observed_total = Decimal((it.text or "").strip().replace(",", "."))
    except InvalidOperation:
        return [
            _violation(
                position_number=pos.position_number,
                field_path="total_price",
                observed=f"<IT>={(it.text or '').strip()!r}",
                expected="a parseable 2dp line total",
            )
        ]
    expected_total = line_total(pos.quantity, pp.unit_price)
    if observed_total != expected_total:
        return [
            _violation(
                position_number=pos.position_number,
                field_path="total_price",
                observed=str(observed_total),
                expected=str(expected_total),
            )
        ]
    return []


def _violation(
    *,
    observed: str,
    expected: str,
    message: str | None = None,
    position_number: str | None = None,
    field_path: str = "unit_price",
) -> Violation:
    if message is None:
        message = (
            f"Price on {position_number} does not survive the GAEB export round-trip ({field_path})"
        )
    return Violation(
        code=GAEB_ROUNDTRIP,
        severity=Severity.KO,
        domain=RuleDomain.ROUNDTRIP,
        message=message,
        position_number=position_number,
        field_path=f"positions[{position_number}].{field_path}" if position_number else None,
        rule_reference="GAEB DA86 export verification; domains/construction/export_gaeb/verify.py",
        observed=observed,
        expected=expected,
        remediation=(
            "fix the exporter or the corrupted file; a GAEB round-trip mismatch discards the output"
        ),
    )
