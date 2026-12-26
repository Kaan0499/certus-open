"""ADDENDA / CHANGE DETECTION for parsed Leistungsverzeichnisse (Wave 2b).

Error class "tender revisions": public tenders are revised between the
original Ausschreibung and the Angebotsfrist by addenda ("Zusatz" /
"Beibringung"). Buyers must SEE what changed before pricing a revised LV, so
this module computes the revision delta between two already-parsed documents.

``diff_lv(old_doc, new_doc) -> LvDiff`` accepts whatever the parser returns
(``ONLVParseResult``) or the parsed tender itself (``StructuredTender``).

Identity: positions are matched on ``Position.position_number``
(``HH.OO.LL.UU.PP[I]``, Z-prefixed) — the stable ÖNORM position key, NOT the
list index. Reordering groups or positions in the document therefore never
fabricates a change; a position number present in ``old`` but absent in
``new`` is ``removed``; one present only in ``new`` is ``added``.

A position counts as ``changed`` when kurztext, langtext, quantity or unit
differs. PRICES ARE DELIBERATELY IGNORED: at ingestion stage the parsed
contract carries no price fields (``PriceStatus.UNPRICED``). If a priced
tender variant is introduced later, extend ``_COMPARED_FIELDS`` as a
deliberate decision. ``langtext``: ``None`` and blank count as the same
state (an absent long text and an empty one are the same revision state).

The diff is advisory data — the compliance rulebook owns severity later.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from spec.contracts.tender import Position, StructuredTender

from .parser import ONLVParseResult

#: Position fields whose difference marks a revision. Price fields are
#: absent at ingestion stage and deliberately not compared.
_COMPARED_FIELDS: tuple[str, ...] = ("kurztext", "langtext", "quantity", "unit")


@dataclass
class PositionChange:
    """One changed position: the differing fields plus old+new snapshots."""

    position_number: str
    changed_fields: list[str]
    old: Position
    new: Position


@dataclass
class LvDiff:
    """The revision delta between two parsed LV documents.

    Three disjoint buckets keyed by ``position_number``. ``changed`` entries
    carry BOTH snapshots so buyers can show old vs new side by side.
    """

    added: list[Position] = field(default_factory=list)
    removed: list[Position] = field(default_factory=list)
    changed: list[PositionChange] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        """True when the new document differs from the old one at all."""
        return bool(self.added or self.removed or self.changed)


def _tender_of(doc: ONLVParseResult | StructuredTender) -> StructuredTender:
    """Unwrap ``ONLVParseResult``; a ``StructuredTender`` passes through."""
    if isinstance(doc, StructuredTender):
        return doc
    tender = getattr(doc, "tender", None)
    if isinstance(tender, StructuredTender):
        return tender
    raise TypeError(
        "diff_lv expects a parsed tender document (ONLVParseResult or "
        f"StructuredTender), got {type(doc).__name__}"
    )


def _field_value(pos: Position, field_name: str) -> object:
    """Comparison value for one field; blank langtext normalizes to None."""
    value = getattr(pos, field_name)
    if field_name == "langtext" and isinstance(value, str):
        return value.strip() or None
    return value


def _changed_fields(old: Position, new: Position) -> list[str]:
    """Names of the compared fields that differ between old and new."""
    return [name for name in _COMPARED_FIELDS if _field_value(old, name) != _field_value(new, name)]


def diff_lv(
    old_doc: ONLVParseResult | StructuredTender,
    new_doc: ONLVParseResult | StructuredTender,
) -> LvDiff:
    """Diff two parsed LV documents into added / removed / changed positions.

    Positions are keyed by ``position_number`` (never list order), so
    document reordering is change-free. Accepts ``ONLVParseResult`` or
    ``StructuredTender`` on both sides; anything else raises ``TypeError``.
    """
    old_positions = {p.position_number: p for p in _tender_of(old_doc).positions}
    new_positions = {p.position_number: p for p in _tender_of(new_doc).positions}

    diff = LvDiff()
    for number, new_pos in new_positions.items():
        old_pos = old_positions.get(number)
        if old_pos is None:
            diff.added.append(new_pos)
            continue
        fields = _changed_fields(old_pos, new_pos)
        if fields:
            diff.changed.append(
                PositionChange(
                    position_number=number, changed_fields=fields, old=old_pos, new=new_pos
                )
            )
    for number, old_pos in old_positions.items():
        if number not in new_positions:
            diff.removed.append(old_pos)
    return diff


__all__ = ["LvDiff", "PositionChange", "diff_lv"]
