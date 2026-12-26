"""BOTTOM-UP CALCULATION CHECK for parsed Leistungsverzeichnisse (Wave 2b).

Error class "arithmetic": an LV states totals per node, and ÖNORM A
2063 arithmetic must hold bottom-up — each parent node's total equals the sum
of its children's totals, and a position total equals quantity × unit price.
A deviation is a quiet bid-corrupting error (a stale copy-paste Summenzeile,
an un-updated quantity) that the pricing engine must not inherit.

``check_bottom_up(doc, *, tolerance=0.005) -> BottomUpFindings`` reports every
deviation ABOVE the relative tolerance (default 0.5 % for rounding) as an
advisory :class:`ArithmeticFinding`. Findings are DATA — the compliance
rulebook decides severity later (P2: report, never judge).

Modes — the returned list records which one ran in ``.mode``:

* ``"priced"`` — at least one position exposes a usable unit price
  (``unit_price`` / ``einheitspreis``). Position totals are computed as
  ``quantity × unit_price`` where no explicit total is stated; a position
  that states BOTH a total and a unit price is checked against
  ``quantity × unit_price``; every hierarchy node that states a total is
  compared against the sum of all position totals beneath its node path
  (leaf-sum semantics: totals on nested nodes are NOT double-counted).
* ``"quantities"`` — no unit prices anywhere (the ingestion-stage contract:
  ``PriceStatus.UNPRICED``). Quantities do NOT aggregate up the ÖNORM
  hierarchy, so the only checkable numbers are EXPLICITLY stated totals:
  node totals are compared against the sum of stated position totals. With
  nothing stated there is nothing to verify — an empty findings list with
  ``mode == "quantities"`` is the honest result, never a fabricated check.

Input: anything exposing ``.positions`` and optionally ``.hierarchy.nodes``
(``StructuredTender``, ``ONLVParseResult``, priced duck-types). Degenerate
input (``None``, no positions, no hierarchy) yields an empty list — no
crash, no fabricated expectations.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from typing import Any

#: Attribute candidates for a position's unit price / stated total and a
#: node's stated total (duck-typed so priced variants plug in without
#: touching the frozen contract).
_UNIT_PRICE_ATTRS: tuple[str, ...] = ("unit_price", "einheitspreis")
_STATED_TOTAL_ATTRS: tuple[str, ...] = ("total", "gesamtpreis", "position_total")
_NODE_TOTAL_ATTRS: tuple[str, ...] = ("total", "gesamtpreis", "summe")

MODE_PRICED = "priced"
MODE_QUANTITIES = "quantities"


@dataclass
class ArithmeticFinding:
    """One deviation found by the bottom-up check (advisory data).

    ``delta`` is ``actual - expected``; ``message`` is a short human-readable
    German explanation for the tender review UI.
    """

    node_key: str
    expected: Decimal
    actual: Decimal
    delta: Decimal
    message: str
    mode: str


class BottomUpFindings(list[ArithmeticFinding]):
    """``list[ArithmeticFinding]`` subclass carrying the mode the check ran in.

    ``mode`` is ``"priced"`` or ``"quantities"`` — see the module docstring.
    """

    __slots__ = ("mode",)

    def __init__(self, mode: str, findings: Iterable[ArithmeticFinding] = ()) -> None:
        super().__init__(findings)
        self.mode = mode


def _as_decimal(value: Any) -> Decimal | None:
    """Best-effort finite Decimal from a duck-typed numeric; None otherwise."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int | float):
        try:
            converted = Decimal(str(value))
        except (DecimalException, ValueError):
            return None
        return converted if converted.is_finite() else None
    if isinstance(value, str):
        text = value.strip()
        try:
            converted = Decimal(text)
        except (DecimalException, ValueError):
            try:
                converted = Decimal(text.replace(",", "."))
            except (DecimalException, ValueError):
                return None
        return converted if converted.is_finite() else None
    return None


def _first_numeric(obj: Any, attrs: tuple[str, ...]) -> Decimal | None:
    """First usable numeric among the candidate attributes, else None."""
    for name in attrs:
        value = _as_decimal(getattr(obj, name, None))
        if value is not None:
            return value
    return None


def _positions_of(doc: Any) -> list[Any]:
    """The document's positions, or [] for degenerate input (never raises)."""
    positions = getattr(doc, "positions", None)
    return list(positions) if isinstance(positions, list | tuple) else []


def _nodes_of(doc: Any) -> list[Any]:
    """The document's hierarchy nodes, or [] when absent (never raises)."""
    hierarchy = getattr(doc, "hierarchy", None)
    nodes = getattr(hierarchy, "nodes", None) if hierarchy is not None else None
    return list(nodes) if isinstance(nodes, list | tuple) else []


def _group_path(pos: Any) -> tuple[str, ...]:
    """The position's level-1..4 ancestry as a string tuple."""
    path = getattr(pos, "group_path", None)
    if isinstance(path, tuple):
        return tuple(str(segment) for segment in path)
    return tuple(
        str(getattr(pos, name, ""))
        for name in ("hauptgruppe", "obergruppe", "leistungsgruppe", "unterleistungsgruppe")
    )


def _node_path(node: Any) -> tuple[str, ...] | None:
    path = getattr(node, "path", None)
    if isinstance(path, tuple | list):
        return tuple(str(segment) for segment in path)
    return None


def _node_key(node: Any) -> str:
    dotted = getattr(node, "dotted", None)
    if isinstance(dotted, str) and dotted:
        return dotted
    path = _node_path(node)
    return ".".join(path) if path else "<unbekannt>"


def _position_key(pos: Any, idx: int) -> str:
    number = getattr(pos, "position_number", None)
    if isinstance(number, str) and number:
        return number
    return f"Position[{idx}]"


def _add_finding(
    findings: list[ArithmeticFinding],
    *,
    tolerance: Decimal,
    node_key: str,
    expected: Decimal,
    actual: Decimal,
    kind: str,
    mode: str,
) -> None:
    """Append a finding when the relative deviation exceeds the tolerance.

    The tolerance is relative to the expected value (expected 0 falls back to
    the actual value as scale); a deviation EXACTLY at the tolerance is not a
    finding — only strictly greater deviations are.
    """
    delta = actual - expected
    scale = abs(expected) if expected != 0 else abs(actual)
    if scale == 0:
        return
    deviation = abs(delta) / scale
    if deviation <= tolerance:
        return
    if kind == "node":
        message = (
            f"Gruppensumme {node_key}: Summe der untergeordneten Positionen "
            f"= {expected}, angegeben = {actual} (Abweichung {deviation:.2%})"
        )
    else:
        message = (
            f"Position {node_key}: Menge × Einheitspreis = {expected}, "
            f"angegebene Summe = {actual} (Abweichung {deviation:.2%})"
        )
    findings.append(
        ArithmeticFinding(
            node_key=node_key,
            expected=expected,
            actual=actual,
            delta=delta,
            message=message,
            mode=mode,
        )
    )


def check_bottom_up(doc: object, *, tolerance: float = 0.005) -> BottomUpFindings:
    """Check a parsed LV document's bottom-up arithmetic; advisory findings.

    Returns a ``BottomUpFindings`` (a ``list[ArithmeticFinding]``) whose
    ``.mode`` attribute says which mode ran — see the module docstring for
    the priced/quantities contract. Degenerate input yields an empty list.
    """
    positions = _positions_of(doc)
    nodes = _nodes_of(doc)
    tol = _as_decimal(tolerance) or Decimal("0.005")

    findings: list[ArithmeticFinding] = []
    mode = MODE_QUANTITIES

    # -- Position totals: effective total per position (document order) ----
    # stated total wins; else quantity × unit price; else None (uncheckable).
    eff_totals: list[Decimal | None] = []
    for idx, pos in enumerate(positions):
        qty = _as_decimal(getattr(pos, "quantity", None))
        unit_price = _first_numeric(pos, _UNIT_PRICE_ATTRS)
        stated = _first_numeric(pos, _STATED_TOTAL_ATTRS)
        if unit_price is not None:
            mode = MODE_PRICED
        if stated is not None:
            effective: Decimal | None = stated
        elif qty is not None and unit_price is not None:
            effective = qty * unit_price
        else:
            effective = None
        eff_totals.append(effective)
        # Position-level check: an explicitly stated total must equal
        # quantity × unit price (price mode only — needs both numbers).
        if stated is not None and unit_price is not None and qty is not None:
            _add_finding(
                findings,
                tolerance=tol,
                node_key=_position_key(pos, idx),
                expected=qty * unit_price,
                actual=stated,
                kind="position",
                mode=MODE_PRICED,
            )

    # -- Node totals: each node that STATES a total must equal the sum of --
    # -- all position totals beneath its path (leaf-sum semantics) --------
    for node in nodes:
        node_total = _first_numeric(node, _NODE_TOTAL_ATTRS)
        path = _node_path(node)
        if node_total is None or not path:
            continue
        child_sum = Decimal(0)
        matched = False
        for pos, effective in zip(positions, eff_totals, strict=True):
            if effective is None:
                continue
            if _group_path(pos)[: len(path)] == path:
                child_sum += effective
                matched = True
        if not matched:
            # Nothing checkable beneath the node: never fabricate a sum.
            continue
        _add_finding(
            findings,
            tolerance=tol,
            node_key=_node_key(node),
            expected=child_sum,
            actual=node_total,
            kind="node",
            mode=MODE_PRICED if mode == MODE_PRICED else MODE_QUANTITIES,
        )

    return BottomUpFindings(mode, findings)


__all__ = [
    "MODE_PRICED",
    "MODE_QUANTITIES",
    "ArithmeticFinding",
    "BottomUpFindings",
    "check_bottom_up",
]
