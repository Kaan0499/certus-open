"""Trade packaging contracts - split an LV into biddable Gewerke packages.

FROZEN. Output of T02, input to T03/T04.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import Field, model_validator

from .base import CertusModel, Confidence, CurrencyCode, Money, new_id

# --------------------------------------------------------------------------
# Trades
# --------------------------------------------------------------------------


class Trade(str, Enum):
    """Austrian Gewerke, aligned to LB-HB Leistungsgruppen families.

    Deliberately coarse: the walking skeleton needs one dispatchable package,
    not a complete Gewerke taxonomy. Unmapped positions go to ``SONSTIGES``.
    """

    BAUMEISTER = "Baumeisterarbeiten"
    ERDBAU = "Erdarbeiten"
    ABBRUCH = "Abbrucharbeiten"
    BETON = "Beton- und Stahlbetonarbeiten"
    MAURER = "Maurerarbeiten"
    ZIMMERER = "Zimmermeisterarbeiten"
    DACHDECKER = "Dachdeckerarbeiten"
    SPENGLER = "Spenglerarbeiten"
    ABDICHTUNG = "Abdichtungsarbeiten"
    FENSTER = "Fenster und Tueren"
    TROCKENBAU = "Trockenbauarbeiten"
    ESTRICH = "Estricharbeiten"
    FLIESEN = "Fliesen- und Plattenarbeiten"
    MALER = "Maler- und Anstricharbeiten"
    BODENBELAG = "Bodenbelagsarbeiten"
    ELEKTRO = "Elektrotechnik"
    HEIZUNG = "Heizungstechnik"
    LUEFTUNG = "Lueftungstechnik"
    SANITAER = "Sanitaertechnik"
    AUFZUG = "Aufzugstechnik"
    GERUEST = "Geruestarbeiten"
    AUSSENANLAGEN = "Aussenanlagen"
    SONSTIGES = "Sonstiges"


class PackageStatus(str, Enum):
    """Lifecycle of a package on its way to a price."""

    DRAFT = "draft"
    """Created by the packager, not yet reviewed."""

    READY = "ready"
    """Human-reviewed, dispatchable to suppliers."""

    DISPATCHED = "dispatched"
    """At least one tokenized price request has been sent."""

    QUOTED = "quoted"
    """At least one supplier quote has been ingested."""

    PRICED = "priced"
    """Reconciled into the PricedLV."""


# --------------------------------------------------------------------------
# Package
# --------------------------------------------------------------------------


class PackageLine(CertusModel):
    """A position placed into a package, with the reason it landed there."""

    position_number: str = Field(..., min_length=1)
    confidence: Confidence = Field(
        1.0, description="Confidence in the trade assignment"
    )
    rationale: Optional[str] = Field(
        None, max_length=1000, description="Why this position belongs to this trade"
    )


class TradePackage(CertusModel):
    """A set of LV positions grouped into one biddable Gewerk.

    Invariants: non-empty, no duplicate positions inside the package.
    Cross-package exclusivity is enforced by ``TradePackageSet``.
    """

    package_id: str = Field(default_factory=lambda: new_id("pkg"))
    tender_id: str = Field(..., min_length=1)
    trade: Trade
    name: str = Field(..., min_length=1, max_length=120)
    status: PackageStatus = PackageStatus.DRAFT

    lines: list[PackageLine] = Field(..., min_length=1)

    los: Optional[str] = Field(None, description="Los / lot identifier, if the LV is split")
    currency: CurrencyCode = "EUR"
    estimated_value: Optional[Money] = Field(
        None, description="Internal cost estimate; NOT shown to suppliers"
    )
    notes: Optional[str] = Field(None, max_length=4000)

    @model_validator(mode="after")
    def _unique_lines(self) -> "TradePackage":
        seen: set[str] = set()
        for line in self.lines:
            if line.position_number in seen:
                raise ValueError(
                    f"position {line.position_number} appears twice in package "
                    f"{self.package_id}"
                )
            seen.add(line.position_number)
        return self

    @property
    def position_numbers(self) -> list[str]:
        return [line.position_number for line in self.lines]

    @property
    def size(self) -> int:
        return len(self.lines)


class TradePackageSet(CertusModel):
    """All packages for one tender. Enforces the partition invariant.

    A position may belong to AT MOST ONE package - otherwise the Preisspiegel
    would double-count it in the Angebotssumme.
    """

    tender_id: str = Field(..., min_length=1)
    packages: list[TradePackage] = Field(default_factory=list)
    unassigned: list[str] = Field(
        default_factory=list,
        description="Position numbers no trade rule matched; must be resolved by a human",
    )

    @model_validator(mode="after")
    def _partition(self) -> "TradePackageSet":
        owner: dict[str, str] = {}
        for pkg in self.packages:
            if pkg.tender_id != self.tender_id:
                raise ValueError(
                    f"package {pkg.package_id} belongs to tender {pkg.tender_id}, "
                    f"not {self.tender_id}"
                )
            for number in pkg.position_numbers:
                if number in owner:
                    raise ValueError(
                        f"position {number} is in two packages: "
                        f"{owner[number]} and {pkg.package_id}"
                    )
                owner[number] = pkg.package_id
        for number in self.unassigned:
            if number in owner:
                raise ValueError(
                    f"position {number} is both unassigned and in package {owner[number]}"
                )
        return self

    @property
    def covered_positions(self) -> set[str]:
        return {n for pkg in self.packages for n in pkg.position_numbers}

    def covers(self, position_numbers: list[str]) -> bool:
        """True when every LV position is either packaged or explicitly unassigned."""
        return set(position_numbers) <= (self.covered_positions | set(self.unassigned))


__all__ = [
    "PackageLine",
    "PackageStatus",
    "Trade",
    "TradePackage",
    "TradePackageSet",
]
