"""T07 — Deterministic Compliance Rulebook.

Implements rules R1–R14 per rules.md. Each rule is a pure function returning
violations. The runner collects all violations and the set of rules evaluated
into a ComplianceReport.

Waste-knowledge rules R15–R18 (Wave 3a, Superform — EBV/AltholzV/DepV/LAGA
disposal regulations) are defined in ``knowledge_de_at.py`` and registered
here following the exact same pattern. They emit WARNING/INFO only — never
KO — so the export gate is unchanged.

Market dimension (P1c): R15–R18 reference GERMAN statutes only (LAGA M20,
AVV, AltholzV, DepV-DE, EBV). They are tagged ``"de"`` in ``RULE_MARKETS``
and are therefore evaluated ONLY for DE-market tenants. Rules absent from
``RULE_MARKETS`` apply to every market. The AT waste-rulebook is a
documented follow-up (P1d) — until it lands, AT tenants simply do not get
German disposal-regulation warnings.

Wave 1 (pricing references) adds R19/R20. They are deliberately NOT tagged
in ``RULE_MARKETS``: they are REFERENCE-based checks (price atlas /
bottom-up Kalkulation), not statute-based, so they apply to BOTH markets.
The reference lookups are region-gated per the tenant market
(``region_from_market``), so a market without atlas coverage (AT today)
evaluates the rules but they stay silent — absence of a reference is never
a violation. Both emit WARNING/INFO only — never KO — so the export gate is
unchanged.

R21 covers the German market: paraphrased German-market LV
knowledge (DIN 18299 / VOB/B) in ``knowledge_vob_de.py``. It is a pure
VISIBILITY rule — ancillary-cost-adjacent positions are surfaced for human
review as INFO, and NO pricing semantics (implied-by-reference vs surcharge)
is encoded: that differs between contracts. DE-market
only, INFO only, never KO.

Paranoid principle: zero missed KO cases. Extra WARNINGs are accepted cost.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any

from spec.contracts.base import KURZTEXT_MAX_LEN, utc_now
from spec.contracts.compliance import (
    ComplianceReport,
    RuleDomain,
    Severity,
    Violation,
)
from spec.contracts.extraction import REVIEW_CONFIDENCE_THRESHOLD
from spec.contracts.priced import (
    Preisspiegel,
    PreisspiegelCell,
    PreisspiegelRow,
    PricedLV,
)
from spec.contracts.supplier import SupplierQuote
from spec.contracts.tender import ItemType, StructuredTender

# Wave 3a waste-knowledge rules (WARNING/INFO only — never KO).
from .knowledge_de_at import (
    waste_altholz_category as _r16,
)
from .knowledge_de_at import (
    waste_avv_class as _r15,
)
from .knowledge_de_at import (
    waste_deponieklasse as _r17,
)
from .knowledge_de_at import (
    waste_ebv_disposal_proof as _r18,
)

# German-market LV knowledge (DIN 18299 / VOB/B
# paraphrases; visibility rule R21 is INFO only, never KO, never a pricing
# decision: the Neben-/Sonderkosten semantics are not
# decided here).
from .knowledge_vob_de import R21, _r21

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Rule codes
# ---------------------------------------------------------------------------

R1 = "COMPLETENESS_UNPRICED_MANDATORY"
R2 = "COMPLETENESS_UNKNOWN_POSITION"
R3 = "OENORM_KURZTEXT_TOO_LONG"
R4 = "OENORM_QUANTITY_SCALE"
R5 = "OENORM_Z_POSITION_MISSING_LANGTEXT"
R6 = "PROVENANCE_MISSING_CITATION"
R7 = "ARITHMETIC_QUOTE_DEVIATION"
R8 = "ROUNDTRIP_PARSE"
R9 = "COMMERCIAL_UNIT_PRICE_OUTLIER"
R10 = "OENORM_Z_FLAG_STATE_SUSPECT"
R11 = "PROVENANCE_LOW_CONFIDENCE"
R12 = "OENORM_UNIT_MISMATCH"
R13 = "COMMERCIAL_BINDE_FRIST_EXPIRED"
R14 = "COMPLETENESS_UNPRICED_EVENTUAL"
R15 = "WASTE_LAGA_M20_AVV_CODE_MISSING"
R16 = "WASTE_ALTHOLZ_CATEGORY_MISSING"
R17 = "WASTE_DEPONIEKLASSE_MISSING"
R18 = "WASTE_EBV_DISPOSAL_PROOF_REQUIRED"
R19 = "PRICE_OUTSIDE_ATLAS_RANGE"
R20 = "MISSING_BOTTOM_UP_VALIDATION"

RULE_CODES: list[str] = [
    R1,
    R2,
    R3,
    R4,
    R5,
    R6,
    R7,
    R8,
    R9,
    R10,
    R11,
    R12,
    R13,
    R14,
    R15,
    R16,
    R17,
    R18,
    R19,
    R20,
    R21,
]

# ---------------------------------------------------------------------------
# R1 — COMPLETENESS_UNPRICED_MANDATORY (KO)
# ---------------------------------------------------------------------------


def _r1(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Every non-Eventualposition must have a selected Einheitspreis."""
    covered = {pp.position_number for pp in plv.positions}
    mandatory = [p for p in tender.positions if p.item_type is not ItemType.EVENTUALPOSITION]
    unpriced_set = set(unpriced_ids) if unpriced_ids else set()
    violations: list[Violation] = []
    for p in mandatory:
        if p.position_number not in covered or p.position_number in unpriced_set:
            violations.append(
                Violation(
                    code=R1,
                    severity=Severity.KO,
                    domain=RuleDomain.COMPLETENESS,
                    message=f"Mandatory position {p.position_number} has no Einheitspreis",
                    position_number=p.position_number,
                    field_path=f"positions[{p.position_number}].unit_price",
                    rule_reference=(
                        "OENORM A 2063 (Angebot: jede Position erhält einen Einheitspreis); "
                        "BVergG 2018 §127 Abs 1 Z 4 (Inhalt der Angebote: Preise je "
                        "Position; Erläuterungspflicht bei fehlendem Preis); "
                        "§141 Abs 1 Z 7 (Ausscheiden unvollständiger/unbehebbarer "
                        "Angebote) [CONFIRM-C8]; Certus-Hausregel: unbepreiste "
                        "Pflichtposition = KO ohne Ausnahme (strenger als §127 Abs 1 Z 4)"
                    ),
                    observed="no Einheitspreis",
                    expected="unit_price set",
                    remediation=(
                        "obtain a grounded supplier price for this position (T05/T06) "
                        "or remove it from the tender scope"
                    ),
                )
            )
    return violations


# ---------------------------------------------------------------------------
# R2 — COMPLETENESS_UNKNOWN_POSITION (KO)
# ---------------------------------------------------------------------------


def _r2(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """PLV position numbers must all exist in the tender."""
    tender_numbers = set(tender.position_numbers)
    violations: list[Violation] = []
    for pp in plv.positions:
        if pp.position_number not in tender_numbers:
            violations.append(
                Violation(
                    code=R2,
                    severity=Severity.KO,
                    domain=RuleDomain.COMPLETENESS,
                    message=(
                        f"PricedLV contains position {pp.position_number} "
                        f"which is not in the tender"
                    ),
                    position_number=pp.position_number,
                    field_path=f"positions[{pp.position_number}].position_number",
                    rule_reference=(
                        "OENORM A 2063 (Positionsnummerierung); "
                        "StructuredTender is the source of truth for position identity"
                    ),
                    observed=pp.position_number,
                    expected="position in tender",
                    remediation=(
                        "correct the position number to match the tender or "
                        "remove the invented position"
                    ),
                )
            )
    return violations


# ---------------------------------------------------------------------------
# R3 — OENORM_KURZTEXT_TOO_LONG (KO, BACKSTOP)
# ---------------------------------------------------------------------------


def _r3(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Kurztext must not exceed KURZTEXT_MAX_LEN (60)."""
    violations: list[Violation] = []
    for pp in plv.positions:
        if len(pp.kurztext) > KURZTEXT_MAX_LEN:
            violations.append(
                Violation(
                    code=R3,
                    severity=Severity.KO,
                    domain=RuleDomain.OENORM,
                    message=(
                        f"Kurztext on {pp.position_number} is "
                        f"{len(pp.kurztext)} chars (max {KURZTEXT_MAX_LEN})"
                    ),
                    position_number=pp.position_number,
                    field_path=f"positions[{pp.position_number}].kurztext",
                    rule_reference=(
                        f"OENORM A 2063 (Kurztext max {KURZTEXT_MAX_LEN} Zeichen) [CONFIRM-C4]"
                    ),
                    observed=f"{len(pp.kurztext)} chars",
                    expected=f"<= {KURZTEXT_MAX_LEN} chars",
                    remediation="truncate the kurztext to the OENORM maximum",
                )
            )
    return violations


# ---------------------------------------------------------------------------
# R4 — OENORM_QUANTITY_SCALE (KO, BACKSTOP)
# ---------------------------------------------------------------------------


def _r4(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Quantity must have exactly 3 decimal places.

    The scale backstop fires whenever the exponent is not exactly ``-3``:
    a Decimal with a non-negative exponent (e.g. ``Decimal("1E+3")`` = 1000,
    zero decimal places) must still fail — ``abs(exponent) != 3`` would let
    it through.
    """
    violations: list[Violation] = []
    for pp in plv.positions:
        q = pp.quantity
        if not q.is_finite() or q.as_tuple().exponent != -3:
            violations.append(
                Violation(
                    code=R4,
                    severity=Severity.KO,
                    domain=RuleDomain.OENORM,
                    message=(
                        f"Quantity on {pp.position_number} is {q} "
                        f"(exactly 3 decimal places required)"
                    ),
                    position_number=pp.position_number,
                    field_path=f"positions[{pp.position_number}].quantity",
                    rule_reference=("OENORM A 2063 (Menge: genau 3 Nachkommastellen) [CONFIRM-C5]"),
                    observed=str(q),
                    expected="exactly 3 decimal places",
                    remediation=(
                        "correct the quantity to exactly 3 decimal places (e.g. 12.500 not 12.5)"
                    ),
                )
            )
    return violations


# ---------------------------------------------------------------------------
# R5 — OENORM_Z_POSITION_MISSING_LANGTEXT (KO, BACKSTOP)
# ---------------------------------------------------------------------------


def _r5(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Z-Position in tender must have a non-blank langtext."""
    violations: list[Violation] = []
    for p in tender.positions:
        if p.is_z_position and not (p.langtext and p.langtext.strip()):
            violations.append(
                Violation(
                    code=R5,
                    severity=Severity.KO,
                    domain=RuleDomain.OENORM,
                    message=(
                        f"Z-Position {p.position_number} is missing a langtext "
                        f"(free-form scope required)"
                    ),
                    position_number=p.position_number,
                    field_path=f"positions[{p.position_number}].langtext",
                    rule_reference=(
                        "OENORM A 2063 (Z-Positionen: frei formulierte Leistung "
                        "braucht Leistungstext); T00 decision record; "
                        "single-language langtext per C10"
                    ),
                    observed=str(p.langtext),
                    expected="non-blank langtext",
                    remediation=("add a free-form Leistungstext describing the Z-Position scope"),
                )
            )
    return violations


# ---------------------------------------------------------------------------
# R6 — PROVENANCE_MISSING_CITATION (KO, BACKSTOP)
# ---------------------------------------------------------------------------


def _r6(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """SUPPLIER_QUOTE prices must have citation and source_quote_id."""
    from spec.contracts.priced import PriceOrigin

    violations: list[Violation] = []
    for pp in plv.positions:
        if pp.origin is PriceOrigin.SUPPLIER_QUOTE:
            if pp.citation is None:
                violations.append(
                    Violation(
                        code=R6,
                        severity=Severity.KO,
                        domain=RuleDomain.PROVENANCE,
                        message=(f"SUPPLIER_QUOTE price on {pp.position_number} missing citation"),
                        position_number=pp.position_number,
                        field_path=f"positions[{pp.position_number}].citation",
                        rule_reference=(
                            "PRD Grounding: no citation = ungrounded = never downstream; "
                            "spec/contracts/priced.py provenance rule"
                        ),
                        observed="citation is None",
                        expected="Citation object",
                        remediation=("add a citation anchoring the price to the supplier document"),
                    )
                )
            if pp.source_quote_id is None:
                violations.append(
                    Violation(
                        code=R6,
                        severity=Severity.KO,
                        domain=RuleDomain.PROVENANCE,
                        message=(
                            f"SUPPLIER_QUOTE price on {pp.position_number} missing source_quote_id"
                        ),
                        position_number=pp.position_number,
                        field_path=f"positions[{pp.position_number}].source_quote_id",
                        rule_reference=(
                            "PRD Grounding: no citation = ungrounded = never downstream; "
                            "spec/contracts/priced.py provenance rule"
                        ),
                        observed="source_quote_id is None",
                        expected="quote id string",
                        remediation=("link the price to the originating SupplierQuote"),
                    )
                )
    return violations


# ---------------------------------------------------------------------------
# R7 — ARITHMETIC_QUOTE_DEVIATION (KO)
# ---------------------------------------------------------------------------


def _r7(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """PLV price must match reconciled selection or source quote."""
    violations: list[Violation] = []

    if preisspiegel is not None:
        rows_by_pos: dict[str, PreisspiegelRow] = {r.position_number: r for r in preisspiegel.rows}
        for pp in plv.positions:
            row = rows_by_pos.get(pp.position_number)
            if row is None or row.selected_supplier_id is None:
                continue
            selected_cell: PreisspiegelCell | None = None
            for c in row.cells:
                if c.supplier_id == row.selected_supplier_id:
                    selected_cell = c
                    break
            if selected_cell is None or selected_cell.unit_price is None:
                continue
            if pp.unit_price != selected_cell.unit_price:
                violations.append(
                    Violation(
                        code=R7,
                        severity=Severity.KO,
                        domain=RuleDomain.ARITHMETIC,
                        message=(
                            f"Price on {pp.position_number}: PLV {pp.unit_price} "
                            f"!= selected {selected_cell.unit_price}"
                        ),
                        position_number=pp.position_number,
                        field_path=f"positions[{pp.position_number}].unit_price",
                        rule_reference=(
                            "priced.py line_total / provenance: a PricedLV price must "
                            "equal the reconciled Preisspiegel selection or its source "
                            "QuoteLine"
                        ),
                        observed=str(pp.unit_price),
                        expected=str(selected_cell.unit_price),
                        remediation=("correct the unit_price to match the reconciled selection"),
                    )
                )
    elif quotes is not None:
        quotes_map: dict[str, SupplierQuote] = {q.quote_id: q for q in quotes}
        for pp in plv.positions:
            if pp.source_quote_id is None:
                continue
            quote = quotes_map.get(pp.source_quote_id)
            if quote is None:
                continue
            for ql in quote.lines:
                if ql.position_number == pp.position_number:
                    if pp.unit_price != ql.unit_price:
                        violations.append(
                            Violation(
                                code=R7,
                                severity=Severity.KO,
                                domain=RuleDomain.ARITHMETIC,
                                message=(
                                    f"Price on {pp.position_number}: PLV "
                                    f"{pp.unit_price} != quote {ql.unit_price}"
                                ),
                                position_number=pp.position_number,
                                field_path=(f"positions[{pp.position_number}].unit_price"),
                                rule_reference=(
                                    "priced.py line_total / provenance: a PricedLV "
                                    "price must equal the reconciled Preisspiegel "
                                    "selection or its source QuoteLine"
                                ),
                                observed=str(pp.unit_price),
                                expected=str(ql.unit_price),
                                remediation=("correct the unit_price to match the source quote"),
                            )
                        )
                    break
    # If neither preisspiegel nor quotes: rule not evaluated (not in rules_run)
    return violations


# ---------------------------------------------------------------------------
# R8 — ROUNDTRIP_PARSE (KO) — via compare_round_trip
# ---------------------------------------------------------------------------


def compare_round_trip(source: StructuredTender, reparsed: StructuredTender) -> list[Violation]:
    """Compare two StructuredTenders for equivalence. Returns KO violations."""
    violations: list[Violation] = []

    # 1. Same set of position numbers
    src_nums = set(source.position_numbers)
    rep_nums = set(reparsed.position_numbers)
    for num in sorted(src_nums - rep_nums):
        violations.append(
            Violation(
                code=R8,
                severity=Severity.KO,
                domain=RuleDomain.ROUNDTRIP,
                message=f"Position {num} missing from reparsed tender",
                position_number=num,
                observed="absent",
                expected="present",
                rule_reference="PRD rule 15 (round-trip or fail); dag.yaml T08",
                remediation="investigate parser loss for this position",
            )
        )
    for num in sorted(rep_nums - src_nums):
        violations.append(
            Violation(
                code=R8,
                severity=Severity.KO,
                domain=RuleDomain.ROUNDTRIP,
                message=f"Extra position {num} in reparsed tender",
                position_number=num,
                observed="present",
                expected="absent",
                rule_reference="PRD rule 15 (round-trip or fail); dag.yaml T08",
                remediation="remove spurious position from reparse",
            )
        )

    # 2. Per-position field comparison
    common = src_nums & rep_nums
    src_by_num = {p.position_number: p for p in source.positions}
    rep_by_num = {p.position_number: p for p in reparsed.positions}
    for num in sorted(common):
        sp = src_by_num[num]
        rp = rep_by_num[num]
        checks = [
            ("kurztext", sp.kurztext, rp.kurztext),
            ("quantity", str(sp.quantity), str(rp.quantity)),
            ("unit", sp.unit, rp.unit),
            ("item_type", sp.item_type.value, rp.item_type.value),
            ("is_z_position", str(sp.is_z_position), str(rp.is_z_position)),
            # Origin marker (herkunftskennzeichen, E4): a dropped '+' must
            # become a loud ROUNDTRIP KO, not a silent meaning change.
            (
                "origin",
                sp.origin.value if sp.origin else "<none>",
                rp.origin.value if rp.origin else "<none>",
            ),
        ]
        for field, src_val, rep_val in checks:
            if src_val != rep_val:
                violations.append(
                    Violation(
                        code=R8,
                        severity=Severity.KO,
                        domain=RuleDomain.ROUNDTRIP,
                        message=f"{field} mismatch on {num}",
                        position_number=num,
                        field_path=f"positions[{num}].{field}",
                        observed=rep_val,
                        expected=src_val,
                        rule_reference="PRD rule 15 (round-trip or fail); dag.yaml T08",
                        remediation=f"correct {field} in reparse to match source",
                    )
                )

    # 3. Z-Position langtext presence
    for num in sorted(common):
        sp = src_by_num[num]
        rp = rep_by_num[num]
        if sp.is_z_position:
            src_lt = bool(sp.langtext and sp.langtext.strip())
            rep_lt = bool(rp.langtext and rp.langtext.strip())
            if src_lt and not rep_lt:
                violations.append(
                    Violation(
                        code=R8,
                        severity=Severity.KO,
                        domain=RuleDomain.ROUNDTRIP,
                        message=f"Z-langtext missing in reparse for {num}",
                        position_number=num,
                        field_path=f"positions[{num}].langtext",
                        observed="None/blank",
                        expected="present",
                        rule_reference="PRD rule 15 (round-trip or fail); dag.yaml T08",
                        remediation="restore Z-Position langtext in reparse",
                    )
                )

    # 4. onlv_version
    if source.onlv_version != reparsed.onlv_version:
        violations.append(
            Violation(
                code=R8,
                severity=Severity.KO,
                domain=RuleDomain.ROUNDTRIP,
                message="onlv_version mismatch",
                observed=str(reparsed.onlv_version),
                expected=str(source.onlv_version),
                rule_reference="PRD rule 15 (round-trip or fail); dag.yaml T08",
                remediation="preserve onlv_version through export/reparse",
            )
        )

    # 5. Group paths
    src_paths = {p.group_path for p in source.positions}
    rep_paths = {p.group_path for p in reparsed.positions}
    if src_paths != rep_paths:
        missing = src_paths - rep_paths
        extra = rep_paths - src_paths
        parts = []
        if missing:
            parts.append(f"missing {missing}")
        if extra:
            parts.append(f"extra {extra}")
        violations.append(
            Violation(
                code=R8,
                severity=Severity.KO,
                domain=RuleDomain.ROUNDTRIP,
                message=f"Hierarchy group paths differ: {'; '.join(parts)}",
                observed=str(rep_paths),
                expected=str(src_paths),
                rule_reference="PRD rule 15 (round-trip or fail); dag.yaml T08",
                remediation="preserve hierarchy structure through export/reparse",
            )
        )

    return violations


def _r8(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """R8 is invoked via compare_round_trip, not run_rulebook. Stub for registry."""
    return []


# ---------------------------------------------------------------------------
# R9 — COMMERCIAL_UNIT_PRICE_OUTLIER (WARNING)
# ---------------------------------------------------------------------------


def _r9(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Selected price is outlier vs peer spread (>2× median or flagged)."""
    if preisspiegel is None:
        return []

    rows_by_pos: dict[str, PreisspiegelRow] = {r.position_number: r for r in preisspiegel.rows}
    violations: list[Violation] = []
    for pp in plv.positions:
        row = rows_by_pos.get(pp.position_number)
        if row is None:
            continue
        selected_cell: PreisspiegelCell | None = None
        for c in row.cells:
            if c.supplier_id == row.selected_supplier_id:
                selected_cell = c
                break
        if selected_cell is None or selected_cell.unit_price is None:
            continue
        quoted = [c.unit_price for c in row.cells if c.unit_price is not None]
        if len(quoted) < 3:
            continue
        sorted_q = sorted(quoted)
        median = sorted_q[len(sorted_q) // 2]
        if selected_cell.is_outlier or (median > 0 and selected_cell.unit_price > 2 * median):
            violations.append(
                Violation(
                    code=R9,
                    severity=Severity.WARNING,
                    domain=RuleDomain.COMMERCIAL,
                    message=(
                        f"Unit price {selected_cell.unit_price} on {pp.position_number} "
                        f"is an outlier (median={median})"
                    ),
                    position_number=pp.position_number,
                    field_path=f"positions[{pp.position_number}].unit_price",
                    rule_reference=(
                        "BVergG price-examination duty (§137) [CONFIRM-C8]; "
                        "OENORM A 2063 (Wertung); T06 preisspiegel.is_outlier"
                    ),
                    observed=str(selected_cell.unit_price),
                    expected=f"within 2× median ({median})",
                    remediation=(
                        "review the selected price against peer quotes; "
                        "consider a different supplier or negotiate"
                    ),
                )
            )
    return violations


# ---------------------------------------------------------------------------
# R10 — OENORM_Z_FLAG_STATE_SUSPECT (WARNING, BACKSTOP)
# ---------------------------------------------------------------------------


def _r10(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Z-prefixed number whose tender position is not Z-flagged."""
    violations: list[Violation] = []
    for pp in plv.positions:
        if pp.position_number.startswith("Z"):
            tp = tender.by_number(pp.position_number)
            if tp is not None and tp.is_z_position is not True:
                violations.append(
                    Violation(
                        code=R10,
                        severity=Severity.WARNING,
                        domain=RuleDomain.OENORM,
                        message=(
                            f"Position {pp.position_number} has Z-prefix but "
                            f"tender position is not Z-flagged"
                        ),
                        position_number=pp.position_number,
                        field_path=f"positions[{pp.position_number}].is_z_position",
                        rule_reference=("OENORM A 2063 Z-Positionen numbering [CONFIRM-C2]"),
                        observed="is_z_position=False",
                        expected="is_z_position=True for Z-prefixed number",
                        remediation=("verify Z-Position flag consistency between PLV and tender"),
                    )
                )
    return violations


# ---------------------------------------------------------------------------
# R11 — PROVENANCE_LOW_CONFIDENCE (WARNING)
# ---------------------------------------------------------------------------


def _r11(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Low-confidence price without human review."""
    violations: list[Violation] = []
    for pp in plv.positions:
        if pp.confidence < REVIEW_CONFIDENCE_THRESHOLD and pp.reviewed_by is None:
            violations.append(
                Violation(
                    code=R11,
                    severity=Severity.WARNING,
                    domain=RuleDomain.PROVENANCE,
                    message=(
                        f"Low confidence ({pp.confidence}) on {pp.position_number} "
                        f"without human review"
                    ),
                    position_number=pp.position_number,
                    field_path=f"positions[{pp.position_number}].confidence",
                    rule_reference=(
                        "spec/contracts/extraction.py REVIEW_CONFIDENCE_THRESHOLD; "
                        "PRD Grounding (NEEDS_REVIEW)"
                    ),
                    observed=f"confidence={pp.confidence}, reviewed_by=None",
                    expected=f"confidence >= {REVIEW_CONFIDENCE_THRESHOLD} or reviewed_by set",
                    remediation=(
                        "have a human reviewer accept this price or obtain a "
                        "higher-confidence quote"
                    ),
                )
            )
    return violations


# ---------------------------------------------------------------------------
# R12 — OENORM_UNIT_MISMATCH (WARNING)
# ---------------------------------------------------------------------------


def _r12(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """PLV unit differs from tender unit (case-insensitive)."""
    violations: list[Violation] = []
    for pp in plv.positions:
        tp = tender.by_number(pp.position_number)
        if tp is not None and pp.unit.upper() != tp.unit.upper():
            violations.append(
                Violation(
                    code=R12,
                    severity=Severity.WARNING,
                    domain=RuleDomain.OENORM,
                    message=(
                        f"Unit mismatch on {pp.position_number}: PLV={pp.unit} vs tender={tp.unit}"
                    ),
                    position_number=pp.position_number,
                    field_path=f"positions[{pp.position_number}].unit",
                    rule_reference=(
                        "OENORM A 2063 (Einheiten); "
                        "T05 unit-verbatim principle (reply_wrong_units fixture)"
                    ),
                    observed=pp.unit,
                    expected=tp.unit,
                    remediation=(
                        "align the PLV unit with the tender unit (case-insensitive match expected)"
                    ),
                )
            )
    return violations


# ---------------------------------------------------------------------------
# R13 — COMMERCIAL_BINDE_FRIST_EXPIRED (WARNING)
# ---------------------------------------------------------------------------


def _r13(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """A quote's Bindefrist has passed."""
    if quotes is None:
        return []
    effective_now = now or utc_now()
    violations: list[Violation] = []
    for q in quotes:
        if q.valid_until is not None and q.valid_until < effective_now:
            violations.append(
                Violation(
                    code=R13,
                    severity=Severity.WARNING,
                    domain=RuleDomain.COMMERCIAL,
                    message=(
                        f"Bindefrist expired for quote {q.quote_id} "
                        f"(valid_until={q.valid_until.isoformat()})"
                    ),
                    field_path=f"quotes[{q.quote_id}].valid_until",
                    rule_reference=(
                        "BVergG 2018 §131 (Zuschlagsfrist: Dauer, Bindungswirkung, "
                        "Hemmung während Nachprüfungsverfahren); "
                        "§127 Abs 2 (Angebotsbindungserklärung) [CONFIRM-C8, C11]"
                    ),
                    observed=q.valid_until.isoformat(),
                    expected=f">= {effective_now.isoformat()}",
                    remediation=(
                        "request a renewed quote with extended Bindefrist from the supplier"
                    ),
                )
            )
    return violations


# ---------------------------------------------------------------------------
# R14 — COMPLETENESS_UNPRICED_EVENTUAL (INFO)
# ---------------------------------------------------------------------------


def _r14(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Unpriced Eventualposition is informational only."""
    covered = {pp.position_number for pp in plv.positions}
    unpriced_set = set(unpriced_ids) if unpriced_ids else set()
    violations: list[Violation] = []
    for p in tender.positions:
        if p.item_type is ItemType.EVENTUALPOSITION and (
            p.position_number not in covered or p.position_number in unpriced_set
        ):
            violations.append(
                Violation(
                    code=R14,
                    severity=Severity.INFO,
                    domain=RuleDomain.COMPLETENESS,
                    message=f"Eventualposition {p.position_number} is unpriced (optional)",
                    position_number=p.position_number,
                    field_path=f"positions[{p.position_number}].unit_price",
                    rule_reference=(
                        "OENORM A 2063 practice: Eventualpositionen optional [CONFIRM-C7]"
                    ),
                    observed="no Einheitspreis",
                    expected="informational — no action required",
                    remediation=None,
                )
            )
    return violations


# ---------------------------------------------------------------------------
# Wave-1 pricing-reference singletons (R19/R20) — lazily built, cached
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _r19_matcher() -> Any:
    """The shared atlas matcher over the packaged example fixture (lazy)."""
    from domains.construction.pricing_atlas import default_atlas_matcher

    return default_atlas_matcher()


@lru_cache(maxsize=1)
def _r20_validator() -> Any:
    """The shared bottom-up validator over the packaged example fixture (lazy)."""
    from domains.construction.kalkulation import KalkulationValidator

    return KalkulationValidator()


# ---------------------------------------------------------------------------
# R19 — PRICE_OUTSIDE_ATLAS_RANGE (WARNING) — Wave 1, pricing references
# ---------------------------------------------------------------------------


def _r19(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
    market: str = "at",
) -> list[Violation]:
    """Unit price far above the valorized atlas range (WARNING).

    Same +15 % tolerance over the reference high as the engine's
    ``price-outside-atlas-range`` soft flag — one convention for "outside the
    reference range". Region-gated per the tenant market; absence of an
    atlas match (or of the fixture) is never a violation. WARNING only — the
    price may legitimately be out of range (scope differences).
    """
    del tender, unpriced_ids, preisspiegel, quotes, now
    from domains.construction.pricing_atlas import region_from_market, valorize_match

    violations: list[Violation] = []
    for pp in plv.positions:
        if pp.unit_price is None or pp.unit_price <= 0 or not pp.kurztext.strip():
            continue
        try:
            match = _r19_matcher().match(
                pp.kurztext,
                unit=pp.unit,
                region=region_from_market(market),
            )
            if match is None:
                continue
            high = valorize_match(match).price_range.high
        except Exception:  # noqa: BLE001 - reference failure must not gate an export
            logger.warning("rulebook R19: atlas lookup failed for %r", pp.kurztext)
            continue
        if high is None or pp.unit_price <= high * Decimal("1.15"):
            continue
        violations.append(
            Violation(
                code=R19,
                severity=Severity.WARNING,
                domain=RuleDomain.COMMERCIAL,
                message=(
                    f"Einheitspreis {pp.unit_price} auf {pp.position_number} liegt über "
                    f"der Atlas-Referenz {high} EUR/{match.unit} (+15 % Toleranz, "
                    f"Baupreisindex-valorisiert, {match.source})"
                ),
                position_number=pp.position_number,
                field_path=f"positions[{pp.position_number}].unit_price",
                rule_reference=(
                    f"Preisreferenz {match.source} "
                    "(datasets/pricing_reference), Baupreisindex-valorisiert; "
                    "gleiche Toleranz wie der Engine-Soft-Flag "
                    "price-outside-atlas-range (D7)"
                ),
                observed=str(pp.unit_price),
                expected=f"<= {high} (+15 % Toleranz) oder begründete Abweichung",
                remediation=(
                    "Preisabweichung von der Atlas-Referenz begründen (z. B. "
                    "abweichender Leistungsumfang) oder Kalkulation/Zuschlag prüfen"
                ),
            )
        )
    return violations


# ---------------------------------------------------------------------------
# R20 — MISSING_BOTTOM_UP_VALIDATION (INFO) — Wave 1, pricing references
# ---------------------------------------------------------------------------


def _r20(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Bottom-up reconstruction deviates, no human signed off (INFO).

    "Missing bottom-up validation": the position price was never validated
    against the bottom-up reconstruction — the validator itself flags REVIEW
    (deviation beyond 20 %) and no human has reviewed the price. Positions
    without a reference are silent (absence of a reference is never a
    violation); a reviewed price carries the human's documented decision.
    INFO only.
    """
    del tender, unpriced_ids, preisspiegel, quotes, now
    violations: list[Violation] = []
    for pp in plv.positions:
        if pp.unit_price is None or pp.unit_price <= 0 or pp.reviewed_by is not None:
            continue
        if not pp.kurztext.strip():
            continue
        try:
            result = _r20_validator().validate(pp.unit_price, pp.kurztext, unit=pp.unit)
        except Exception:  # noqa: BLE001 - reference failure must not gate an export
            logger.warning("rulebook R20: bottom-up validation failed for %r", pp.kurztext)
            continue
        if result.status != "REVIEW":
            continue
        violations.append(
            Violation(
                code=R20,
                severity=Severity.INFO,
                domain=RuleDomain.PROVENANCE,
                message=(
                    f"Einheitspreis {pp.unit_price} auf {pp.position_number} ohne "
                    f"dokumentierte Bottom-up-Validierung: "
                    f"{result.message or 'Bottom-up-Rekonstruktion weicht ab'}"
                ),
                position_number=pp.position_number,
                field_path=f"positions[{pp.position_number}].unit_price",
                rule_reference=(
                    f"Kalkulationsreferenz {result.source} "
                    "(datasets/pricing_reference); D8 "
                    "bottom-up soft check (Wave 1)"
                ),
                observed=str(pp.unit_price),
                expected="Bottom-up-Validierung dokumentiert oder menschlich geprüft",
                remediation=(
                    "Bottom-up-Kalkulation gegen den Preis laufen lassen "
                    "(POST /api/v1/pricing/validate-bottom-up) oder den Preis "
                    "menschlich prüfen lassen"
                ),
            )
        )
    return violations


# ---------------------------------------------------------------------------
# Rulebook registry
# ---------------------------------------------------------------------------

#: All rules evaluated by run_rulebook, keyed by code.
#: R8 is excluded — it is invoked via compare_round_trip, not run_rulebook.
RULEBOOK: dict[str, tuple[RuleDomain, str]] = {
    R1: (RuleDomain.COMPLETENESS, "Mandatory positions must be priced"),
    R2: (RuleDomain.COMPLETENESS, "PLV positions must exist in tender"),
    R3: (RuleDomain.OENORM, "Kurztext <= 60 chars"),
    R4: (RuleDomain.OENORM, "Quantity exactly 3dp"),
    R5: (RuleDomain.OENORM, "Z-Position langtext required"),
    R6: (RuleDomain.PROVENANCE, "SUPPLIER_QUOTE needs citation + quote_id"),
    R7: (RuleDomain.ARITHMETIC, "Price must match reconciled selection"),
    R9: (RuleDomain.COMMERCIAL, "Outlier detection vs peer spread"),
    R10: (RuleDomain.OENORM, "Z-prefix flag consistency"),
    R11: (RuleDomain.PROVENANCE, "Low confidence needs review"),
    R12: (RuleDomain.OENORM, "PLV unit must match tender unit"),
    R13: (RuleDomain.COMMERCIAL, "Bindefrist expiry check"),
    R14: (RuleDomain.COMPLETENESS, "Unpriced Eventualposition notice"),
    R15: (RuleDomain.COMPLETENESS, "Disposal positions need an AVV/LAGA waste class (INFO)"),
    R16: (RuleDomain.COMPLETENESS, "Altholz needs an AltholzV category A I–A IV/PCB (WARNING)"),
    R17: (RuleDomain.COMPLETENESS, "Disposal positions need a Deponieklasse (INFO/WARNING)"),
    R18: (RuleDomain.COMPLETENESS, "Hazardous fractions need EBV disposal proof (WARNING)"),
    R19: (RuleDomain.COMMERCIAL, "Unit price far above the valorized atlas range (WARNING)"),
    R20: (RuleDomain.PROVENANCE, "Bottom-up reference deviation unvalidated/unreviewed (INFO)"),
    R21: (RuleDomain.COMPLETENESS, "Ancillary-cost-adjacent positions need review (INFO)"),
}

#: Rules that require preisspiegel to be evaluated.
_PREISSPIEGEL_REQUIRED: frozenset[str] = frozenset({R9})

#: Rules that require quotes to be evaluated.
_QUOTES_REQUIRED: frozenset[str] = frozenset({R13})

#: Rules that require either preisspiegel or quotes to be evaluated.
_EITHER_REQUIRED: frozenset[str] = frozenset({R7})

#: Rules that resolve references per-market region and receive the ``market``
#: kwarg (R19 region-gates the atlas lookup; R20's validator is
#: region-agnostic and needs no market).
_MARKET_AWARE: frozenset[str] = frozenset({R19})

#: Market scope per rule (P1c). A rule tagged with a market is evaluated ONLY
#: for tenants of that market; rules ABSENT from this map apply to ALL
#: markets. R15–R18 cite German statutes (LAGA/AVV, AltholzV, DepV-DE, EBV)
#: and are therefore DE-only; the AT waste rulebook is a documented follow-up.
#: R19/R20 (Wave 1, pricing references) are deliberately ABSENT: they are
#: reference-based (price atlas / bottom-up Kalkulation), not statute-based, so
#: they apply to BOTH markets — the lookups region-gate per org market
#: (``region_from_market``) and a market without reference coverage (AT
#: today) evaluates them but they stay silent. Existing scoping untouched.
#: R21 (DE pilot, DIN 18299 / VOB/B paraphrases) is DE-only like R15–R18.
RULE_MARKETS: dict[str, str] = {
    R15: "de",
    R16: "de",
    R17: "de",
    R18: "de",
    R21: "de",
}


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def run_rulebook(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None = None,
    preisspiegel: Preisspiegel | None = None,
    quotes: list[SupplierQuote] | None = None,
    now: datetime | None = None,
    market: str = "at",
) -> ComplianceReport:
    """Run all applicable rules against a PricedLV.

    Returns a ComplianceReport with violations and rules_run.
    The gate is ``report.export_blocked`` (any KO).

    ``market`` selects the tenant's procurement market (``"at"`` | ``"de"``;
    default ``"at"`` per the org default). Rules tagged in ``RULE_MARKETS``
    with a different market are NOT evaluated: they appear neither in
    ``rules_run`` nor in the violations.
    """
    rule_dispatch: dict[str, Callable[..., list[Violation]]] = {
        R1: _r1,
        R2: _r2,
        R3: _r3,
        R4: _r4,
        R5: _r5,
        R6: _r6,
        R7: _r7,
        R9: _r9,
        R10: _r10,
        R11: _r11,
        R12: _r12,
        R13: _r13,
        R14: _r14,
        R15: _r15,
        R16: _r16,
        R17: _r17,
        R18: _r18,
        R19: _r19,
        R20: _r20,
        R21: _r21,
    }

    all_violations: list[Violation] = []
    rules_run: list[str] = []

    kwargs = {
        "plv": plv,
        "tender": tender,
        "unpriced_ids": unpriced_ids,
        "preisspiegel": preisspiegel,
        "quotes": quotes,
        "now": now,
    }

    for code in [
        R1,
        R2,
        R3,
        R4,
        R5,
        R6,
        R7,
        R9,
        R10,
        R11,
        R12,
        R13,
        R14,
        R15,
        R16,
        R17,
        R18,
        R19,
        R20,
        R21,
    ]:
        # Skip rules whose inputs are absent
        if code in _PREISSPIEGEL_REQUIRED and preisspiegel is None:
            continue
        if code in _QUOTES_REQUIRED and quotes is None:
            continue
        if code in _EITHER_REQUIRED and preisspiegel is None and quotes is None:
            continue
        # Market scope (P1c): rules absent from RULE_MARKETS apply to every
        # market; a tagged rule runs only for its own market. Skipped rules
        # appear neither in rules_run nor as violations.
        if RULE_MARKETS.get(code, market) != market:
            continue

        func = rule_dispatch[code]
        call_kwargs: dict[str, Any] = dict(kwargs)
        if code in _MARKET_AWARE:  # reference rules resolve per-market region
            call_kwargs["market"] = market
        violations = func(**call_kwargs)
        all_violations.extend(violations)
        rules_run.append(code)

    return ComplianceReport(
        tender_id=plv.tender_id,
        subject_id=plv.priced_lv_id,
        subject_type="PricedLV",
        validator_version="t07-1.0",
        rules_run=sorted(rules_run),
        violations=all_violations,
    )


__all__ = [
    "R1",
    "R2",
    "R3",
    "R4",
    "R5",
    "R6",
    "R7",
    "R8",
    "R9",
    "R10",
    "R11",
    "R12",
    "R13",
    "R14",
    "R15",
    "R16",
    "R17",
    "R18",
    "R19",
    "R20",
    "R21",
    "RULEBOOK",
    "RULE_CODES",
    "RULE_MARKETS",
    "compare_round_trip",
    "run_rulebook",
]
