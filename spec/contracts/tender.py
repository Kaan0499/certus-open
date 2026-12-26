"""Tender structure contracts - OENORM A 2063 / LB-HB.

FROZEN. Workers import these types; they do not redefine or extend them.

Encoded OENORM constraints
--------------------------
1. Five-level hierarchy:
   Hauptgruppe > Obergruppe > Leistungsgruppe > Unterleistungsgruppe > Position.
2. ``Position.kurztext`` <= 60 characters (hard reject).
3. ``Position.quantity`` has exactly 3 decimal places (hard reject on more).
4. ``Position.item_type`` in {Grundposition, Eventualposition, Zuschlagsposition,
   Pauschalposition}.
5. ``Position.is_z_position`` marks a freely formulated (non-library) item.
6. A Zuschlagsposition must name the position it surcharges.
7. A Pauschalposition is quantity 1.000, unit PA.
8. An Eventualposition never counts toward the Angebotssumme.
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum, IntEnum
from typing import Optional

from pydantic import Field, field_validator, model_validator

from .base import (
    CertusModel,
    Citation,
    CurrencyCode,
    Kurztext,
    OenormCode,
    OenormIndex,
    Percent,
    Quantity,
    UnitOfMeasure,
    new_id,
)

# --------------------------------------------------------------------------
# Enums
# --------------------------------------------------------------------------


class HierarchyLevel(IntEnum):
    """OENORM A 2063 five-level Leistungsverzeichnis hierarchy."""

    HAUPTGRUPPE = 1
    OBERGRUPPE = 2
    LEISTUNGSGRUPPE = 3
    UNTERLEISTUNGSGRUPPE = 4
    POSITION = 5


#: Levels that live in ``Hierarchy.nodes``. Level 5 lives in ``StructuredTender.positions``.
GROUP_LEVELS: tuple[HierarchyLevel, ...] = (
    HierarchyLevel.HAUPTGRUPPE,
    HierarchyLevel.OBERGRUPPE,
    HierarchyLevel.LEISTUNGSGRUPPE,
    HierarchyLevel.UNTERLEISTUNGSGRUPPE,
)


class ItemType(str, Enum):
    """OENORM A 2063 Positionsart."""

    GRUNDPOSITION = "Grundposition"
    EVENTUALPOSITION = "Eventualposition"
    ZUSCHLAGSPOSITION = "Zuschlagsposition"
    PAUSCHALPOSITION = "Pauschalposition"


class PositionOrigin(str, Enum):
    """OENORM A 2063 ``herkunftskennzeichen`` — the XSD's closed enumeration.

    The official schema editions (2011-05-01 / 2015-07-15 / 2021-03-15,
    ``ontypdef.xsd``) define ``herkunftskennzeichen.type`` as exactly these
    two values (E4, field validation):

    * ``+`` — Ergänzungsposition: the position text was taken from an
      Ergänzungs-LB (a manufacturer/library supplement to the Leistungsbuch).
    * ``Z`` — frei formulierte Position (Z-Position, not from any LB).

    ``None`` on the contract means the source stated no marker (a plain
    library position). Real evidence: ``+`` on 1,116/1,116 positions in two
    of real-world files and on thousands of public manufacturer
    positions (Knauf/Bauder/Metz/Domico), ``Z`` on 5,371 positions across
    four files — previously ``+`` was silently dropped and would not have
    survived a T09 round-trip (R8).
    """

    ERGAENZUNG = "+"
    Z_POSITION = "Z"


class PriceStatus(str, Enum):
    """Whether the LV carries prices. The walking skeleton ingests UNPRICED."""

    UNPRICED = "unpriced"
    PRICED = "priced"


#: Unit that OENORM uses for a lump-sum position.
PAUSCHAL_UNIT = "PA"


# --------------------------------------------------------------------------
# Hierarchy
# --------------------------------------------------------------------------


class HierarchyNode(CertusModel):
    """One group node (levels 1..4) of the OENORM hierarchy.

    ``path`` is the full ancestry of two-digit codes, root-first, and its length
    must equal the numeric level. E.g. an Unterleistungsgruppe (level 4) has
    ``path == ("01", "02", "03", "04")``.
    """

    level: HierarchyLevel
    path: tuple[OenormCode, ...] = Field(
        ..., description="Root-first two-digit ancestry; len(path) == level"
    )
    bezeichnung: Kurztext = Field(..., description="Group title, <= 60 chars")
    langtext: Optional[str] = Field(
        None, description="Vorbemerkung / long description for this group"
    )
    citation: Optional[Citation] = Field(
        None, description="Where in the source document this group was found"
    )

    @model_validator(mode="after")
    def _check_level(self) -> "HierarchyNode":
        if self.level not in GROUP_LEVELS:
            raise ValueError(
                "HierarchyNode carries levels 1..4 only; level 5 (Position) "
                "belongs in StructuredTender.positions"
            )
        if len(self.path) != int(self.level):
            raise ValueError(
                f"path {self.path} has {len(self.path)} segments but level "
                f"{self.level.name} requires {int(self.level)}"
            )
        return self

    @property
    def code(self) -> str:
        """This node's own two-digit code."""
        return self.path[-1]

    @property
    def parent_path(self) -> tuple[str, ...]:
        return self.path[:-1]

    @property
    def dotted(self) -> str:
        return ".".join(self.path)


class Hierarchy(CertusModel):
    """The group tree of a Leistungsverzeichnis (levels 1..4).

    Invariants: unique paths; every non-root node has a declared parent.
    """

    nodes: list[HierarchyNode] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_tree(self) -> "Hierarchy":
        seen: set[tuple[str, ...]] = set()
        for node in self.nodes:
            if node.path in seen:
                raise ValueError(f"duplicate hierarchy path {node.dotted}")
            seen.add(node.path)
        for node in self.nodes:
            if node.level is HierarchyLevel.HAUPTGRUPPE:
                continue
            if node.parent_path not in seen:
                raise ValueError(
                    f"orphan node {node.dotted}: parent "
                    f"{'.'.join(node.parent_path)} is not declared"
                )
        return self

    def get(self, path: tuple[str, ...]) -> Optional[HierarchyNode]:
        for node in self.nodes:
            if node.path == tuple(path):
                return node
        return None

    def contains(self, path: tuple[str, ...]) -> bool:
        return self.get(path) is not None

    def children(self, path: tuple[str, ...]) -> list[HierarchyNode]:
        return [n for n in self.nodes if n.parent_path == tuple(path)]


# --------------------------------------------------------------------------
# Position
# --------------------------------------------------------------------------


class Position(CertusModel):
    """A single LV line item (hierarchy level 5).

    Identity is ``position_number`` (unique within a tender).
    """

    hauptgruppe: OenormCode
    obergruppe: OenormCode
    leistungsgruppe: OenormCode
    unterleistungsgruppe: OenormCode
    ordinal: OenormCode = Field(..., description="Two-digit position number within the ULG")
    index: Optional[OenormIndex] = Field(
        None, description="Single-letter Positionsindex (variant marker)"
    )

    kurztext: Kurztext = Field(..., description="OENORM A 2063 Kurztext - HARD max 60 characters")
    langtext: Optional[str] = Field(None, description="Full Leistungsbeschreibung")

    quantity: Quantity = Field(..., description="Menge - exactly 3 decimal places")
    unit: UnitOfMeasure = Field(..., description="Einheit, max 4 chars (m2, m3, STK, PA)")

    item_type: ItemType = ItemType.GRUNDPOSITION
    is_z_position: bool = Field(
        False,
        description="True = freely formulated Z-Position (not from a Leistungsbuch)",
    )
    origin: Optional[PositionOrigin] = Field(
        None,
        description=(
            "herkunftskennzeichen: '+' = Ergänzungsposition (text from an "
            "Ergänzungs-LB), 'Z' = frei formulierte Position; None = no marker "
            "stated by the source"
        ),
    )
    lb_reference: Optional[str] = Field(
        None,
        description="Leistungsbuch reference (e.g. 'LB-HB 020'); None for Z-Positionen",
    )

    zuschlag_basis: Optional[str] = Field(
        None,
        description="position_number this Zuschlagsposition surcharges (required for that type)",
    )
    zuschlag_percent: Optional[Percent] = Field(
        None, description="Surcharge percentage, if the Zuschlag is expressed as %"
    )

    wesentliche_position: bool = Field(
        False, description="Wesentliche Position per OENORM B 2110 / BVergG"
    )
    citation: Optional[Citation] = Field(None, description="Source anchor for this position")

    # -- validators ------------------------------------------------------

    @field_validator("kurztext")
    @classmethod
    def _kurztext_single_line(cls, v: str) -> str:
        # The 60-char cap is enforced by the Kurztext annotation; a Kurztext
        # must additionally be one line - newlines belong in langtext.
        if "\n" in v or "\r" in v:
            raise ValueError("kurztext must be a single line; use langtext for detail")
        return v

    @field_validator("unit")
    @classmethod
    def _normalise_unit(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def _check_oenorm_rules(self) -> "Position":
        # Origin marker (herkunftskennzeichen) consistency. Back-compat: a
        # Z-Position always carries marker 'Z' — derive it when a caller
        # (legacy dialect, GAEB adapter, synthetic corpus, stored payloads)
        # sets only the boolean, so the marker survives the round trip. The
        # guarded assignment re-runs this validator once with origin set and
        # terminates there.
        if self.is_z_position and self.origin is None:
            self.origin = PositionOrigin.Z_POSITION
        if self.origin is PositionOrigin.Z_POSITION and not self.is_z_position:
            raise ValueError(
                "origin='Z' contradicts is_z_position=False: a position marked "
                "'Z' (frei formuliert) is by definition a Z-Position"
            )
        if self.origin is PositionOrigin.ERGAENZUNG and self.is_z_position:
            raise ValueError(
                "origin='+' (Ergänzungsposition from an Ergänzungs-LB) "
                "contradicts is_z_position=True (frei formulierte Position)"
            )
        # A library reference and a Z-Position are mutually exclusive.
        if self.lb_reference is not None and self.is_z_position:
            raise ValueError(
                "is_z_position=True contradicts lb_reference: a Z-Position is by "
                "definition not taken from a Leistungsbuch"
            )
        # A Z-Position must carry its own full text - nothing else describes it.
        if self.is_z_position and not (self.langtext and self.langtext.strip()):
            raise ValueError("a Z-Position requires a langtext (free-form scope)")

        if self.item_type is ItemType.ZUSCHLAGSPOSITION:
            if not self.zuschlag_basis:
                raise ValueError(
                    "Zuschlagsposition requires zuschlag_basis (the position_number it surcharges)"
                )
            if self.zuschlag_basis == self.position_number:
                raise ValueError("Zuschlagsposition cannot surcharge itself")
        else:
            if self.zuschlag_basis is not None or self.zuschlag_percent is not None:
                raise ValueError(
                    "zuschlag_basis/zuschlag_percent are only valid on a Zuschlagsposition"
                )

        if self.item_type is ItemType.PAUSCHALPOSITION:
            if self.unit.upper() != PAUSCHAL_UNIT:
                raise ValueError(
                    f"Pauschalposition must use unit '{PAUSCHAL_UNIT}', got {self.unit!r}"
                )
            if self.quantity != 1:
                raise ValueError("Pauschalposition must have quantity 1.000")
        return self

    # -- derived ---------------------------------------------------------

    @property
    def group_path(self) -> tuple[str, str, str, str]:
        """The level-1..4 ancestry this position hangs under."""
        return (
            self.hauptgruppe,
            self.obergruppe,
            self.leistungsgruppe,
            self.unterleistungsgruppe,
        )

    @property
    def position_number(self) -> str:
        """Canonical Certus position number: ``HH.OO.LL.UU.PP[I]``, ``Z``-prefixed."""
        base = ".".join(self.group_path) + "." + self.ordinal + (self.index or "")
        return f"Z{base}" if self.is_z_position else base

    @property
    def oenorm_short_number(self) -> str:
        """Classic OENORM short form ``LLUUPPI`` (Leistungsgruppe..Index)."""
        return f"{self.leistungsgruppe}{self.unterleistungsgruppe}{self.ordinal}{self.index or ''}"

    @property
    def counts_toward_total(self) -> bool:
        """Eventualpositionen are quoted but excluded from the Angebotssumme."""
        return self.item_type is not ItemType.EVENTUALPOSITION


# --------------------------------------------------------------------------
# Tender
# --------------------------------------------------------------------------


class StructuredTender(CertusModel):
    """A parsed, unpriced Leistungsverzeichnis. Output of T01, input to T02."""

    tender_id: str = Field(default_factory=lambda: new_id("tnd"))
    title: str = Field(..., min_length=1, description="Bauvorhaben / project title")
    auftraggeber: Optional[str] = Field(None, description="Contracting authority")
    source_document_id: str = Field(
        ..., min_length=1, description="ID of the uploaded .ONLV artifact"
    )
    currency: CurrencyCode = "EUR"
    price_status: PriceStatus = PriceStatus.UNPRICED

    hierarchy: Hierarchy = Field(default_factory=Hierarchy)
    positions: list[Position] = Field(..., min_length=1)

    onlv_version: Optional[str] = Field(
        None, description="OENORM A 2063 schema version declared by the source file"
    )
    umsatzsteuer_percent: Percent = Field(
        default=Decimal("20.00"),
        description="Austrian USt rate applied at export; default 20%",
    )

    @model_validator(mode="after")
    def _check_tender(self) -> "StructuredTender":
        numbers: set[str] = set()
        for pos in self.positions:
            if pos.position_number in numbers:
                raise ValueError(f"duplicate position_number {pos.position_number}")
            numbers.add(pos.position_number)

        # Every position must hang under a declared ULG (level 4).
        if self.hierarchy.nodes:
            for pos in self.positions:
                if not self.hierarchy.contains(pos.group_path):
                    raise ValueError(
                        f"position {pos.position_number} references undeclared "
                        f"Unterleistungsgruppe {'.'.join(pos.group_path)}"
                    )

        # Every Zuschlagsposition must point at a position that exists.
        for pos in self.positions:
            if pos.zuschlag_basis and pos.zuschlag_basis not in numbers:
                raise ValueError(
                    f"position {pos.position_number} surcharges unknown "
                    f"position {pos.zuschlag_basis}"
                )
        return self

    def by_number(self, position_number: str) -> Optional[Position]:
        for pos in self.positions:
            if pos.position_number == position_number:
                return pos
        return None

    @property
    def position_numbers(self) -> list[str]:
        return [p.position_number for p in self.positions]


__all__ = [
    "GROUP_LEVELS",
    "PAUSCHAL_UNIT",
    "Hierarchy",
    "HierarchyLevel",
    "HierarchyNode",
    "ItemType",
    "Position",
    "PositionOrigin",
    "PriceStatus",
    "StructuredTender",
]
