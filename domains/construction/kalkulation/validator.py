"""KalkulationValidator — SOFT sanity check of a suggested price (D8).

Rebuilds the unit price bottom-up from the packaged reference (rates +
Zuschlag), brings the reference price to today via the D3 Valorizer (Baupreisindex)
and compares. Absence of a reference is NOT a flag: no build match returns a
harmless OK pass. A deviation beyond the threshold returns REVIEW — never a
hard KO, the human decides (pricing is a gated, human-confirmed flow).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from domains.construction.vault.ingestion import Valorizer
from spec.contracts.pricing_reference import BottomUpValidation, Components

from .builder import KalkulationBuilder
from .rules import RulesBundle, load_fixture

_CENT = Decimal("0.01")


class KalkulationValidator:
    """Soft bottom-up validation against the reference Kalkulation."""

    def __init__(
        self,
        bundle: RulesBundle | None = None,
        *,
        builder: KalkulationBuilder | None = None,
        valorizer: Valorizer | None = None,
    ) -> None:
        self.bundle = bundle if bundle is not None else load_fixture()
        self.builder = builder if builder is not None else KalkulationBuilder(self.bundle)
        # D3 Valorizer (vault/ingestion): Baupreisindex by default; injectable
        # for tests / alternative index sources (Valorizer takes any index).
        self.valorizer = valorizer if valorizer is not None else Valorizer()

    def validate(
        self,
        suggested_price: Decimal,
        position_text: str,
        *,
        unit: str | None = None,
        deviation_threshold: float = 0.20,
    ) -> BottomUpValidation:
        """Compare ``suggested_price`` with the valorized bottom-up rebuild."""
        label = self.bundle.source_label or self.bundle.source
        result = self.builder.build(position_text, unit=unit)
        if result is None:
            return BottomUpValidation(
                status="OK",
                message=f"Keine Kalkulationsreferenz für diese Position ({label})",
                source=self.bundle.source,
            )

        suggested = Decimal(str(suggested_price))
        raw = result.reconstructed_price
        outcome = self.valorizer.outcome(raw, self.bundle.price_date)
        valorized = outcome.price.quantize(_CENT, rounding=ROUND_HALF_UP)
        adjusted = outcome.tag != "valorized:none"

        deviation: float | None = None
        if valorized > 0:
            deviation = round(float((suggested - valorized) / valorized), 4)
        status = "OK"
        if deviation is not None and abs(deviation) > deviation_threshold:
            status = "REVIEW"

        vintage = (
            f"({label}, valorisiert, Index {outcome.tag})"
            if adjusted
            else (
                f"({label}, Stand {self.bundle.price_date.strftime('%d.%m.%Y')}, "
                "nicht valorisiert — kein Indexwert für das Preisdatum)"
            )
        )
        if deviation is None:
            message = f"Bottom-up-Rekonstruktion nicht vergleichbar {vintage}"
        else:
            richtung = "über" if deviation >= 0 else "unter"
            percent = round(abs(deviation) * 100)
            message = (
                f"Vorschlagspreis liegt {percent} % {richtung} der "
                f"Bottom-up-Rekonstruktion {vintage}"
            )
            if status == "REVIEW":
                message += " — prüfen"

        return BottomUpValidation(
            status=status,
            reconstructed_price=valorized,
            deviation=deviation,
            components=Components(
                labor=result.labor_total.quantize(_CENT, rounding=ROUND_HALF_UP),
                total=valorized,
            ),
            message=message,
            source=self.bundle.source,
        )
