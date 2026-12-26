"""KalkulationBuilder — bottom-up reconstruction of reference unit prices.

Reconstructs an Einheitspreis from its cost build: sum the
cost lines per group (Lohn / Sonstiges), apply the surcharge
(Zuschlag) to EACH group, round the total to 2dp (OENORM A 2063 money), and
check the reconstruction against the fixture's stated Einheitspreis. All
money math is exact Decimal; the total is rounded once, at the end.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from .rules import Build, BuildLine, RateEntry, RulesBundle, load_fixture

_CENT = Decimal("0.01")
_Q4 = Decimal("0.0001")
_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9äöüß]+")
#: A desc token at least this long may prefix-match a longer query token
#: (befest. -> befestigen, mont. -> montieren).
_PREFIX_MIN = 4
#: Minimum share of a build's description tokens the query must hit.
_MATCH_THRESHOLD = 0.34
#: Share of a build's reconstruction that may miss the stated Einheitspreis.
EP_TOLERANCE = Decimal("0.02")
_UNIT_BONUS = Decimal("0.02")


def _round2(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass
class KalkulationResult:
    """One verified bottom-up reconstruction."""

    position_code: str
    description: str
    unit: str | None
    zuschlag_percent: Decimal
    #: Group totals INCLUDING the Zuschlag (4dp, unrounded groups).
    labor_total: Decimal
    sonstiges_total: Decimal
    #: (Lohn + Zuschlag_Lohn) + (Sonstiges + Zuschlag_Sonstiges), 2dp.
    reconstructed_price: Decimal
    fixture_einheitspreis: Decimal
    delta: Decimal
    within_tolerance: bool
    match_score: float


def _tokens(text: str) -> list[str]:
    return [token for token in _TOKEN_SPLIT_RE.split(text.lower()) if token]


def _tokens_match(desc_token: str, text_token: str) -> bool:
    if desc_token == text_token:
        return True
    shorter, longer = sorted((desc_token, text_token), key=len)
    return len(shorter) >= _PREFIX_MIN and longer.startswith(shorter)


def _match_score(build_desc: str, position_text: str) -> float:
    """Token-overlap score: share of the build's description tokens matched."""
    desc_tokens = _tokens(build_desc)
    if not desc_tokens:
        return 0.0
    text_tokens = _tokens(position_text)
    matched = sum(1 for d in desc_tokens if any(_tokens_match(d, t) for t in text_tokens))
    return matched / len(desc_tokens)


class KalkulationBuilder:
    """Reconstruct reference unit prices bottom-up (rates + Zuschlag)."""

    def __init__(self, bundle: RulesBundle | None = None) -> None:
        self.bundle = bundle if bundle is not None else load_fixture()

    def resolve_kalkulation_build(
        self, position_text: str, *, unit: str | None = None
    ) -> Build | None:
        """Best-matching build for a German position text (None: none)."""
        best: Build | None = None
        best_score = 0.0
        for build in self.bundle.builds:
            score = _match_score(build.description, position_text)
            if score < _MATCH_THRESHOLD:
                continue
            if unit and build.unit and build.unit == unit:
                score += float(_UNIT_BONUS)
            if score > best_score:
                best, best_score = build, score
        return best

    def build_from_components(
        self,
        components: list[BuildLine],
        rates: dict[str, RateEntry],
        zuschlag_percent: float | str | Decimal = 20.0,
    ) -> tuple[Decimal, Decimal, Decimal]:
        """Generic bottom-up path: (labor_total, sonstiges_total, reconstructed).

        Groups = sum(qty*rate) per cost_type; each group gets the Zuschlag;
        the total is rounded to 2dp once. A line without an inline rate is
        resolved from ``rates`` (component -> (rate, unit, cost_type)); an
        unresolvable rate fails loud (P2).
        """
        percent = Decimal(str(zuschlag_percent))
        multiplier = Decimal(1) + percent / Decimal(100)
        labor_raw = Decimal(0)
        sonstiges_raw = Decimal(0)
        for line in components:
            rate = line.rate
            if rate is None:
                entry = rates.get(line.component)
                if entry is None:
                    raise ValueError(
                        f"Kalkulationszeile {line.component}: weder Inline-Rate noch "
                        "Rate aus der Regeltabelle auflösbar"
                    )
                rate = entry.rate
            amount = line.qty * rate
            if line.cost_type == "Lohn":
                labor_raw += amount
            else:
                sonstiges_raw += amount
        labor_total = labor_raw * multiplier
        sonstiges_total = sonstiges_raw * multiplier
        reconstructed = _round2(labor_total + sonstiges_total)
        return (
            labor_total.quantize(_Q4, rounding=ROUND_HALF_UP),
            sonstiges_total.quantize(_Q4, rounding=ROUND_HALF_UP),
            reconstructed,
        )

    def build(self, position_text: str, *, unit: str | None = None) -> KalkulationResult | None:
        """Reconstruct the best-matching build; None when nothing matches."""
        build = self.resolve_kalkulation_build(position_text, unit=unit)
        if build is None:
            return None
        labor_total, sonstiges_total, reconstructed = self.build_from_components(
            list(build.lines),
            self.bundle.rates,
            self.bundle.default_zuschlag_percent,
        )
        delta = reconstructed - build.einheitspreis
        within = abs(delta) <= EP_TOLERANCE
        if not within:
            raise ValueError(
                f"Kalkulationsreferenz {build.position_code}: Bottom-up-Rekonstruktion "
                f"{reconstructed} weicht um {delta} vom Einheitspreis "
                f"{build.einheitspreis} ab (Toleranz {EP_TOLERANCE})"
            )
        return KalkulationResult(
            position_code=build.position_code,
            description=build.description,
            unit=build.unit,
            zuschlag_percent=self.bundle.default_zuschlag_percent,
            labor_total=labor_total,
            sonstiges_total=sonstiges_total,
            reconstructed_price=reconstructed,
            fixture_einheitspreis=build.einheitspreis,
            delta=delta,
            within_tolerance=within,
            match_score=_match_score(build.description, position_text),
        )
