"""Hypothesis strategies: valid Certus domain objects (frozen contracts).

Every strategy produces instances that pass the frozen-contract validators, so
an invariant failure can only come from the ENGINE (parser/exporter/packager/
reconciler/rulebook), never from a malformed fixture.

Round-trip caveats are handled by the caller (see test_invariants.py): the
exporter does not serialize ``index``/``wesentliche_position`` today, so the
supported round-trip domain excludes indexed positions and asserts R8
equivalence (the engine's own definition of identity).
"""

from __future__ import annotations

import string
from decimal import Decimal

from hypothesis import strategies as st

from spec.contracts.base import Citation
from spec.contracts.priced import (
    PricedLV,
    PricedPosition,
    PriceOrigin,
)
from spec.contracts.supplier import (
    QuoteLine,
    QuoteStatus,
    SupplierQuote,
)
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    PriceStatus,
    StructuredTender,
)

# ---------------------------------------------------------------------------
# Primitive strategies
# ---------------------------------------------------------------------------

CODE_ALPHABET = string.ascii_uppercase + string.digits

CODE = st.text(alphabet=CODE_ALPHABET, min_size=2, max_size=2)
INDEX = st.text(alphabet=string.ascii_uppercase, min_size=1, max_size=1)


#: Contract-valid Kurztext: the Position validator strips whitespace and
#: requires >=1 char, so a whitespace-only string (e.g. " ") would raise
#: ValidationError and make Hypothesis shrink-thrash on the error. Filter to
#: strings that survive stripping AND the 60-char cap.
def _nonblank(s: str) -> bool:
    return bool(s.strip()) and len(s.strip()) <= 60


KURZTEXT = st.text(
    alphabet=string.ascii_letters + " äöüÄÖÜß0123456789-.,()/%",
    min_size=1,
    max_size=60,
).filter(lambda s: "\n" not in s and "\r" not in s and _nonblank(s))

#: Hypothesis decimals: 0..1e6 with at most 3 decimal places (contract pads to
#: exactly 3dp). Never negative.
QUANTITY = st.decimals(min_value=Decimal(0), max_value=Decimal(1000000), places=3)

#: Money / unit price: 0..1e7 with at most 2 decimal places.
MONEY = st.decimals(min_value=Decimal(0), max_value=Decimal(10000000), places=2)

UNITS = st.sampled_from(["m2", "m3", "m", "lfm", "STK", "kg", "t", "h", "ifm", "ifh", "PA", "stk"])
CONFIDENCE = st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False)
LANGTEXT = st.text(
    alphabet=string.ascii_letters + " äöüÄÖÜß0123456789.,\n",
    min_size=1,
    max_size=200,
).filter(lambda s: bool(s.strip()))
LB_REF = st.sampled_from(["LB-HB 020", "LB-HT 014", "LB-VI 001", "LB-HB 040"])

SUPPLIER_ID = st.text(alphabet=string.ascii_letters + string.digits, min_size=8, max_size=20)
TOKEN = st.just("tok_" + "x" * 40)  # 44 chars >= TOKEN_MIN_LEN (32)

TITLE_TEXT = st.text(alphabet=string.ascii_letters + " 0123456789", min_size=1, max_size=80).filter(
    lambda s: bool(s.strip())
)
DOC_ID = st.text(alphabet=string.ascii_letters + string.digits, min_size=4, max_size=24)


def _unique_codes(n: int) -> st.SearchStrategy[list[str]]:
    """n unique two-char codes (for path uniqueness within a level)."""
    return st.lists(CODE, min_size=n, max_size=n, unique=True)


def _ulgs() -> st.SearchStrategy[list[tuple[str, str, str, str]]]:
    """Generate distinct 4-level group paths (HG,OG,LG,ULG).

    NOTE: the drawn values are tuples of STRINGS — tuples containing lists are
    unhashable and would blow up Hypothesis's shrinking (seen in the first run).
    """
    return st.one_of(
        st.tuples(
            _unique_codes(1),
            _unique_codes(1),
            _unique_codes(1),
            _unique_codes(1),
        ).map(lambda t: [(t[0][0], t[1][0], t[2][0], t[3][0])]),
        st.tuples(
            _unique_codes(3),
            _unique_codes(3),
            _unique_codes(3),
            _unique_codes(3),
        ).map(lambda t: list(zip(*t, strict=True))),
    ).filter(lambda paths: len(set(paths)) == len(paths))


def _hierarchy_for(paths: list[tuple[str, str, str, str]]) -> Hierarchy:
    """Build a valid Hierarchy containing every 4-level path (parents declared)."""
    nodes: list[HierarchyNode] = []
    seen: set[tuple[str, ...]] = set()
    for hg, og, lg, ulg in paths:
        for path, level, bez in (
            ((hg,), HierarchyLevel.HAUPTGRUPPE, "Hauptgruppe"),
            ((hg, og), HierarchyLevel.OBERGRUPPE, "Obergruppe"),
            ((hg, og, lg), HierarchyLevel.LEISTUNGSGRUPPE, "Leistungsgruppe"),
            ((hg, og, lg, ulg), HierarchyLevel.UNTERLEISTUNGSGRUPPE, "Unterleistungsgruppe"),
        ):
            if path in seen:
                continue
            seen.add(path)
            nodes.append(HierarchyNode(level=level, path=path, bezeichnung=f"{bez} {path[-1]}"))
    return Hierarchy(nodes=nodes)


@st.composite
def _position_composite(
    draw,
    path: tuple[str, str, str, str],
    ordinal: str,
    index: str | None,
    force_z: bool = False,
    force_zuschlag: bool = False,
    base_number: str | None = None,
    force_type: ItemType | None = None,
) -> Position:
    """Draw a contract-valid Position under ``path``.

    Cross-field constraints are satisfied by construction (no retry thrash):
    - Pauschalposition => quantity 1.000, unit PA
    - is_z_position=True  => langtext set, lb_reference None
    - Zuschlagsposition   => zuschlag_basis set, no lb_reference, no Z-flag

    ``force_type`` is threaded at DRAW TIME so the quantity/unit/item_type
    coupling is satisfied by construction — never post-hoc ``model_copy``,
    which bypasses pydantic v2 validators (see code review WS-S1).
    """
    # Zuschlagsposition requires a real basis position that only the tender
    # level knows, so it is NEVER drawn randomly here — only via force_zuschlag
    # with base_number set. Drawing it randomly produced ValidationError and
    # made Hypothesis shrink-thrash on the error.
    if force_type is not None:
        item_type = force_type
    else:
        item_type = draw(
            st.sampled_from(
                [
                    ItemType.GRUNDPOSITION,
                    ItemType.EVENTUALPOSITION,
                    ItemType.PAUSCHALPOSITION,
                ]
            )
        )
    if force_zuschlag:
        item_type = ItemType.ZUSCHLAGSPOSITION
    is_z = force_z or (item_type is not ItemType.ZUSCHLAGSPOSITION and draw(st.booleans()))

    quantity = draw(QUANTITY)
    unit = draw(UNITS)
    if item_type is ItemType.PAUSCHALPOSITION:
        quantity = Decimal("1.000")
        unit = "PA"

    lb_reference = None
    if not is_z and item_type is not ItemType.ZUSCHLAGSPOSITION:
        lb_reference = draw(st.one_of(st.none(), LB_REF))

    langtext = None
    if is_z:
        langtext = draw(LANGTEXT)

    zuschlag_basis = None
    zuschlag_percent = None
    if item_type is ItemType.ZUSCHLAGSPOSITION:
        zuschlag_basis = base_number  # must be a real tender position number
        if draw(st.booleans()):
            zuschlag_percent = draw(MONEY)

    return Position(
        hauptgruppe=path[0],
        obergruppe=path[1],
        leistungsgruppe=path[2],
        unterleistungsgruppe=path[3],
        ordinal=ordinal,
        index=index,
        kurztext=draw(KURZTEXT),
        langtext=langtext,
        quantity=quantity,
        unit=unit,
        item_type=item_type,
        is_z_position=is_z,
        lb_reference=lb_reference,
        zuschlag_basis=zuschlag_basis,
        zuschlag_percent=zuschlag_percent,
        wesentliche_position=draw(st.booleans()),
    )


@st.composite
def tender_strategy(
    draw,
    max_positions: int = 12,
    include_zuschlag: bool = False,
    index_ok: bool = True,
    version: str | None = "A2063",
    min_indexed: int = 0,
    min_eventual: int = 0,
    min_other: int = 0,
) -> StructuredTender:
    """A valid StructuredTender (all item types, Z-Positionen, 3dp quantities).

    ``min_indexed`` / ``min_eventual`` / ``min_other`` GUARANTEE at least that
    many indexed / Eventual- / non-Eventual (mandatory) positions — never rely
    on ``pytest.skip`` inside a ``@given`` test (a skip aborts the WHOLE test on
    the first drawn example, silently leaving the invariant unverified; a
    guaranteed feature is deterministic instead).
    """
    paths = draw(_ulgs())
    hierarchy = _hierarchy_for(paths)

    n_total = draw(
        st.integers(
            min_value=max(1, min_indexed, min_eventual + min_other),
            max_value=max_positions,
        )
    )
    positions: list[Position] = []
    per_ulg: dict[tuple[str, str, str, str], int] = dict.fromkeys(paths, 0)
    #: Guarantee features at DRAW TIME (deterministic, contract-safe, no
    #: skip-hiding and no post-hoc model_copy that bypasses validation).
    remaining_eventual = min_eventual
    remaining_other = min_other
    for i in range(n_total):
        path = draw(st.sampled_from(paths))
        per_ulg[path] += 1
        ordinal = f"{per_ulg[path]:02d}"
        index = None
        if index_ok:
            index = (
                draw(INDEX)
                if (min_indexed and i < min_indexed)
                else draw(st.one_of(st.none(), INDEX))
            )
        force_type = None
        if remaining_eventual > 0:
            force_type = ItemType.EVENTUALPOSITION
            remaining_eventual -= 1
        elif remaining_other > 0:
            force_type = ItemType.GRUNDPOSITION
            remaining_other -= 1
        positions.append(
            draw(
                _position_composite(
                    path,
                    ordinal,
                    index,
                    force_z=draw(st.booleans()) and not include_zuschlag,
                    force_type=force_type,
                )
            )
        )
    assert remaining_eventual == 0, "min_eventual not met (generator bug)"
    assert remaining_other == 0, "min_other not met (generator bug)"
    if include_zuschlag:
        # One Zuschlagsposition surcharging an existing position.
        base = next(p for p in positions if p.zuschlag_basis is None)
        extra = draw(
            _position_composite(
                (
                    base.hauptgruppe,
                    base.obergruppe,
                    base.leistungsgruppe,
                    base.unterleistungsgruppe,
                ),
                "99",
                None,
                force_zuschlag=True,
                base_number=base.position_number,
            )
        )
        positions.append(extra)

    auftraggeber = draw(
        st.one_of(st.none(), st.sampled_from(["Stadt Wien", "Land NOe", "DEMOFIN", "BBG"]))
    )
    return StructuredTender(
        title=draw(TITLE_TEXT),
        auftraggeber=auftraggeber,
        source_document_id=draw(DOC_ID),
        currency="EUR",
        price_status=PriceStatus.UNPRICED,
        hierarchy=hierarchy,
        positions=positions,
        onlv_version=version,
    )


# ---------------------------------------------------------------------------
# Quote strategies
# ---------------------------------------------------------------------------


@st.composite
def quote_strategy(
    draw,
    position_numbers: list[str],
    n_lines: int | None = None,
    allow_ungrounded: bool = False,
    conf_low: bool = False,
) -> SupplierQuote:
    """A valid SupplierQuote over the given position numbers.

    ``conf_low=True`` forces every line below the auto-select threshold so the
    Preisspiegel selection-safety invariant is exercised.
    """
    numbers = draw(
        st.lists(
            st.sampled_from(position_numbers),
            min_size=0,
            max_size=len(position_numbers),
            unique=True,
        )
    )
    if n_lines is not None:
        numbers = numbers[:n_lines]
    conf = st.floats(min_value=0.75, max_value=1.0)
    if conf_low:
        conf = st.floats(min_value=0.0, max_value=0.74)

    lines = []
    for num in numbers:
        line = draw(
            st.builds(
                QuoteLine,
                position_number=st.just(num),
                unit_price=MONEY,
                quantity=st.one_of(st.none(), QUANTITY),
                unit=st.one_of(st.none(), UNITS),
                total_price=st.one_of(st.none(), MONEY),
                confidence=conf,
                citation=st.one_of(
                    st.none(),
                    st.builds(
                        Citation,
                        source_document_id=st.text(alphabet="abc", min_size=3, max_size=10),
                        page=st.integers(min_value=1, max_value=10),
                        clause=st.one_of(
                            st.none(), st.text(alphabet="L123", min_size=1, max_size=6)
                        ),
                        snippet=st.one_of(st.none(), st.text(min_size=3, max_size=60)),
                    ),
                ),
            )
        )
        lines.append(line)

    if allow_ungrounded and lines and draw(st.booleans()):
        lines[0] = lines[0].model_copy(update={"citation": None})

    return SupplierQuote(
        request_id="req_xxx",
        token=draw(TOKEN),
        tender_id="tnd_xxx",
        package_id="pkg_xxx",
        supplier_id=draw(SUPPLIER_ID),
        status=QuoteStatus.PARSED if lines else QuoteStatus.RECEIVED,
        currency="EUR",
        lines=lines,
        source_document_id="src_xxx",
        source_format="pdf",
    )


# ---------------------------------------------------------------------------
# PricedLV / Preisspiegel strategies (for compliance-soundness invariants)
# ---------------------------------------------------------------------------


@st.composite
def priced_lv_strategy(draw, tender: StructuredTender) -> PricedLV:
    """A fully-clean PricedLV: every mandatory position priced, grounded, cited."""
    positions: list[PricedPosition] = []
    for pos in tender.positions:
        positions.append(
            PricedPosition(
                position_number=pos.position_number,
                kurztext=pos.kurztext,
                quantity=pos.quantity,
                unit=pos.unit,
                item_type=pos.item_type,
                unit_price=draw(MONEY),
                origin=PriceOrigin.SUPPLIER_QUOTE,
                source_quote_id="qte_xxx",
                source_supplier_id="sup_xxx",
                citation=Citation(source_document_id="src_xxx", page=1, clause="L1"),
                confidence=1.0,
            )
        )
    return PricedLV(
        tender_id=tender.tender_id,
        source_document_id=tender.source_document_id,
        positions=positions,
    )


__all__ = [
    "CODE",
    "CODE_ALPHABET",
    "CONFIDENCE",
    "DOC_ID",
    "INDEX",
    "KURZTEXT",
    "LANGTEXT",
    "LB_REF",
    "MONEY",
    "QUANTITY",
    "SUPPLIER_ID",
    "TITLE_TEXT",
    "TOKEN",
    "UNITS",
    "priced_lv_strategy",
    "quote_strategy",
    "tender_strategy",
]
