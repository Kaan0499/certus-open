"""KalkulationRules — load + structurally validate the build fixture.

The fixture (datasets/pricing_reference/example_site_overhead_builds.json)
carries rate rules (LOHN_RATE / EQUIP_RATE / MATERIAL_RATE / ZUSCHLAG) and
bottom-up builds whose lines sum to the stated Einheitspreis. Structural
validation fails loud (P2): a build line whose rate is neither inline nor
resolvable from the rate table is a data bug, never a silent zero.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

#: Default fixture: invented example builds; pass a path to use your own data.
DEFAULT_FIXTURE_PATH = (
    Path(__file__).resolve().parents[3]
    / "datasets"
    / "pricing_reference"
    / "example_site_overhead_builds.json"
)

#: cost_type each rate rule_type feeds (two groups: Lohn vs Sonstiges).
_RULE_COST_TYPE = {"LOHN_RATE": "Lohn", "EQUIP_RATE": "Sonstiges", "MATERIAL_RATE": "Sonstiges"}

#: cost_type every build line must carry.
_COST_TYPES = ("Lohn", "Sonstiges")


def _dec(value: object, what: str) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Fixturedatei: {what} ist keine Zahl: {value!r}")
    return Decimal(str(value))


@dataclass(frozen=True)
class RuleRow:
    """One fixture rule as it lands in ``kalkulation_rules``."""

    rule_type: str
    component: str
    rate: Decimal | None = None
    unit: str | None = None
    percentage: Decimal | None = None
    base: str | None = None


@dataclass(frozen=True)
class RateEntry:
    """One rate from the fixture, with its unit and the group it prices."""

    rate: Decimal
    unit: str | None
    cost_type: str


@dataclass(frozen=True)
class BuildLine:
    """One cost line of a bottom-up build (component x qty x rate)."""

    component: str
    qty: Decimal
    rate: Decimal
    cost_type: str
    group: str | None = None


@dataclass(frozen=True)
class Build:
    """One reference build: lines + Herstellkosten groups + Einheitspreis."""

    position_code: str
    description: str
    unit: str | None
    lines: tuple[BuildLine, ...]
    herstellkosten_lohn: Decimal
    herstellkosten_sonstiges: Decimal
    einheitspreis: Decimal


@dataclass(frozen=True)
class RulesBundle:
    """Validated fixture content: surcharge default, rate table, builds."""

    source: str
    source_label: str
    region: str
    price_date: date
    default_zuschlag_percent: Decimal
    zuschlag_base: str
    rates: dict[str, RateEntry] = field(default_factory=dict)
    rule_rows: tuple[RuleRow, ...] = field(default_factory=tuple)
    builds: tuple[Build, ...] = field(default_factory=tuple)


def _parse_line(raw: dict, rates: dict[str, RateEntry], position_code: str) -> BuildLine:
    component = str(raw.get("component") or "").strip()
    if not component:
        raise ValueError(f"Build {position_code}: Zeile ohne Komponente")
    cost_type = str(raw.get("cost_type") or "").strip()
    if cost_type not in _COST_TYPES:
        raise ValueError(
            f"Build {position_code}, {component}: cost_type {cost_type!r} "
            f"erwartet aus {_COST_TYPES}"
        )
    qty = _dec(raw.get("qty"), f"Build {position_code}, {component}: qty")
    if qty < 0:
        raise ValueError(f"Build {position_code}, {component}: negative Menge {qty}")
    rate_raw = raw.get("rate")
    if rate_raw is None:
        entry = rates.get(component)
        if entry is None:
            raise ValueError(
                f"Build {position_code}, {component}: weder Inline-Rate noch "
                "Rate aus der Regeltabelle auflösbar"
            )
        rate = entry.rate
    else:
        rate = _dec(rate_raw, f"Build {position_code}, {component}: rate")
        entry = rates.get(component)
        if entry is not None and entry.rate != rate:
            raise ValueError(
                f"Build {position_code}, {component}: Inline-Rate {rate} widerspricht "
                f"Regeltabelle {entry.rate}"
            )
    group_raw = raw.get("group")
    group = str(group_raw).strip() if group_raw else None
    return BuildLine(component=component, qty=qty, rate=rate, cost_type=cost_type, group=group)


def _parse_build(raw: dict, rates: dict[str, RateEntry]) -> Build:
    code = str(raw.get("position_code") or "").strip()
    if not code:
        raise ValueError("Build ohne position_code")
    description = str(raw.get("description") or "").strip()
    if not description:
        raise ValueError(f"Build {code}: Beschreibung fehlt")
    lines_raw = raw.get("lines")
    if not isinstance(lines_raw, list) or not lines_raw:
        raise ValueError(f"Build {code}: keine Zeilen")
    lines = tuple(_parse_line(line, rates, code) for line in lines_raw)
    return Build(
        position_code=code,
        description=description,
        unit=(str(raw.get("unit")).strip() or None) if raw.get("unit") else None,
        lines=lines,
        herstellkosten_lohn=_dec(raw.get("herstellkosten_lohn"), f"Build {code}: HK Lohn"),
        herstellkosten_sonstiges=_dec(
            raw.get("herstellkosten_sonstiges"), f"Build {code}: HK Sonst"
        ),
        einheitspreis=_dec(raw.get("einheitspreis"), f"Build {code}: Einheitspreis"),
    )


def load_fixture(path: Path | str | None = None) -> RulesBundle:
    """Load + validate a build fixture (default: committed example data)."""
    fixture_path = Path(path) if path is not None else DEFAULT_FIXTURE_PATH
    with fixture_path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)

    rates: dict[str, RateEntry] = {}
    rule_rows: list[RuleRow] = []
    zuschlag_percent: Decimal | None = None
    zuschlag_base = "LOHN_UND_SONSTIGES"
    for rule in raw.get("rules", []):
        rule_type = str(rule.get("rule_type") or "").strip()
        component = str(rule.get("component") or "").strip()
        if not component:
            raise ValueError(f"Regel ohne Komponente: {rule!r}")
        if rule_type == "ZUSCHLAG":
            zuschlag_percent = _dec(rule.get("percentage"), f"ZUSCHLAG {component}: percentage")
            zuschlag_base = str(rule.get("base") or zuschlag_base)
            rule_rows.append(
                RuleRow(
                    rule_type=rule_type,
                    component=component,
                    percentage=zuschlag_percent,
                    base=zuschlag_base,
                )
            )
            continue
        cost_type = _RULE_COST_TYPE.get(rule_type)
        if cost_type is None:
            raise ValueError(f"Unbekannter rule_type {rule_type!r} für {component}")
        rate = _dec(rule.get("rate"), f"{rule_type} {component}: rate")
        if rate <= 0:
            raise ValueError(f"{rule_type} {component}: Rate muss > 0 sein, got {rate}")
        unit = rule.get("unit")
        unit_clean = (str(unit).strip() or None) if unit else None
        rates[component] = RateEntry(rate=rate, unit=unit_clean, cost_type=cost_type)
        rule_rows.append(
            RuleRow(rule_type=rule_type, component=component, rate=rate, unit=unit_clean)
        )
    if zuschlag_percent is None:
        raise ValueError("Fixturedatei ohne ZUSCHLAG-Regel (default_zuschlag_percent unbestimmbar)")
    if not rates:
        raise ValueError("Fixturedatei ohne Rate-Regeln")

    builds_raw = raw.get("builds")
    if not isinstance(builds_raw, list) or not builds_raw:
        raise ValueError("Fixturedatei ohne Builds")
    builds = tuple(_parse_build(build, rates) for build in builds_raw)

    return RulesBundle(
        source=str(raw.get("source") or "EXAMPLE"),
        source_label=str(raw.get("source_label") or ""),
        region=str(raw.get("region") or "DE"),
        price_date=date.fromisoformat(str(raw.get("price_date") or "2019-01-01")),
        default_zuschlag_percent=zuschlag_percent,
        zuschlag_base=zuschlag_base,
        rates=rates,
        rule_rows=tuple(rule_rows),
        builds=builds,
    )
