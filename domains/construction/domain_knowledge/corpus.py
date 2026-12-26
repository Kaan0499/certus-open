"""Loader + validator for the curated domain-knowledge corpus (D2 ingestion).

The corpus YAML (``data/domain_knowledge.yaml``) is the committed, reviewed
form of DOMAIN_KNOWLEDGE_BASE.md v1.0 — the verified disposal-domain
research. This module parses and VALIDATES it (confidence legend, dates,
range sanity, natural-key uniqueness) and exposes typed accessors.

Nothing here upgrades a claim: rows the KB flagged "verify"/UNKNOWN keep
that tag and are surfaced as such (never guessed).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from importlib import resources
from typing import Any

import yaml

#: The KB confidence legend — the only legal confidence tags.
CONFIDENCE_TAGS = frozenset({"HIGH", "MEDIUM", "LOW", "UNKNOWN"})

#: The P1b market switch — a row applies to exactly one market ("de" | "at").
#: Inlined literal (not imported from core.organizations) to keep the corpus
#: loader dependency-free; core.organizations.MARKETS mirrors this set.
MARKET_TAGS = frozenset({"at", "de"})

#: Tolerant default for rows without a ``market`` tag (old corpus files):
#: the Austrian path stays the default, matching core.organizations.
DEFAULT_CORPUS_MARKET = "at"

_CORPUS_RESOURCE = "data/domain_knowledge.yaml"


def _as_date(value: Any) -> date:
    """Accept ISO strings or YAML date objects."""
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _parse_market(value: Any, where: str) -> str:
    """Parse the market tag (tolerant: absent/None -> "at"; case-insensitive)."""
    if value is None:
        return DEFAULT_CORPUS_MARKET
    market = str(value).strip().lower()
    if market not in MARKET_TAGS:
        raise ValueError(f"{where}: market {value!r} outside {sorted(MARKET_TAGS)}")
    return market


@dataclass(frozen=True)
class RegulationRow:
    system: str
    ref: str
    effective_from: date
    confidence: str
    note: str | None = None
    market: str = DEFAULT_CORPUS_MARKET


@dataclass(frozen=True)
class ClassRow:
    system: str
    code: str
    label: str
    effective_from: date
    obsolete_from: date | None = None
    superseded_by: str | None = None
    alias_of: str | None = None
    confidence: str = "MEDIUM"
    note: str | None = None
    market: str = DEFAULT_CORPUS_MARKET


@dataclass(frozen=True)
class SynonymRow:
    canonical: str
    terms: tuple[str, ...]
    confidence: str


@dataclass(frozen=True)
class CostRangeRow:
    material: str
    classes: tuple[str, ...]
    eur_per_tonne_min: float
    eur_per_tonne_max: float
    confidence: str
    note: str | None = None


@dataclass(frozen=True)
class DensityRow:
    material: str
    t_per_m3_min: float | None
    t_per_m3_max: float | None
    confidence: str
    note: str | None = None


@dataclass(frozen=True)
class FacilityRegisterRow:
    name: str
    jurisdiction: str
    facility_types: tuple[str, ...]
    url: str
    currency: str
    confidence: str
    note: str | None = None


@dataclass(frozen=True)
class Corpus:
    version: str
    regulations: tuple[RegulationRow, ...]
    classes: tuple[ClassRow, ...]
    synonyms: tuple[SynonymRow, ...]
    canonical_class_map: dict[str, str]
    cost_ranges: tuple[CostRangeRow, ...]
    densities: tuple[DensityRow, ...]
    facility_registers: tuple[FacilityRegisterRow, ...]
    source: str | None = None

    def cost_range_for(self, class_code: str) -> CostRangeRow | None:
        """First cost range whose class list contains ``class_code``."""
        for row in self.cost_ranges:
            if class_code in row.classes:
                return row
        return None

    def density_for(self, material: str) -> DensityRow | None:
        """Case-insensitive exact material lookup (UNKNOWN rows → None bounds)."""
        wanted = material.strip().lower()
        for row in self.densities:
            if row.material.lower() == wanted:
                return row
        return None

    def obsolete_classes(self) -> tuple[ClassRow, ...]:
        """Every class carrying an ``obsolete_from`` (the hard-veto set)."""
        return tuple(c for c in self.classes if c.obsolete_from is not None)


def _require_confidence(value: Any, where: str) -> str:
    tag = str(value).upper()
    if tag not in CONFIDENCE_TAGS:
        raise ValueError(
            f"{where}: confidence tag {value!r} outside KB legend {sorted(CONFIDENCE_TAGS)}"
        )
    return tag


def _parse_regulations(raw: list[dict[str, Any]]) -> tuple[RegulationRow, ...]:
    rows = []
    for item in raw:
        for key in ("system", "ref", "effective_from", "confidence"):
            if key not in item:
                raise ValueError(f"regulation missing {key!r}: {item!r}")
        rows.append(
            RegulationRow(
                system=str(item["system"]),
                ref=str(item["ref"]),
                effective_from=_as_date(item["effective_from"]),
                confidence=_require_confidence(item["confidence"], f"regulation {item['ref']}"),
                note=item.get("note"),
                market=_parse_market(item.get("market"), f"regulation {item['ref']}"),
            )
        )
    keys = {(r.system, r.ref) for r in rows}
    if len(keys) != len(rows):
        raise ValueError("duplicate (system, ref) natural key in regulations")
    return tuple(rows)


def _parse_classes(raw: list[dict[str, Any]]) -> tuple[ClassRow, ...]:
    rows = []
    for item in raw:
        for key in ("system", "code", "label", "effective_from"):
            if key not in item:
                raise ValueError(f"class missing {key!r}: {item!r}")
        rows.append(
            ClassRow(
                system=str(item["system"]),
                code=str(item["code"]),
                label=str(item["label"]),
                effective_from=_as_date(item["effective_from"]),
                obsolete_from=_as_date(item["obsolete_from"])
                if item.get("obsolete_from")
                else None,
                superseded_by=item.get("superseded_by"),
                alias_of=item.get("alias_of"),
                confidence=_require_confidence(
                    item.get("confidence", "MEDIUM"), f"class {item['code']}"
                ),
                note=item.get("note"),
                market=_parse_market(item.get("market"), f"class {item['code']}"),
            )
        )
    keys = [(c.system, c.code) for c in rows]
    if len(set(keys)) != len(keys):
        dupes = {k for k in keys if keys.count(k) > 1}
        raise ValueError(f"duplicate (system, code) natural key in classes: {sorted(dupes)}")
    return tuple(rows)


def _parse_synonyms(raw: list[dict[str, Any]]) -> tuple[SynonymRow, ...]:
    rows = []
    for item in raw:
        if "canonical" not in item or not item.get("terms"):
            raise ValueError(f"synonym row needs canonical + non-empty terms: {item!r}")
        rows.append(
            SynonymRow(
                canonical=str(item["canonical"]),
                terms=tuple(str(t) for t in item["terms"]),
                confidence=_require_confidence(
                    item.get("confidence", "MEDIUM"), f"synonym {item['canonical']}"
                ),
            )
        )
    return tuple(rows)


def _parse_cost_ranges(raw: list[dict[str, Any]]) -> tuple[CostRangeRow, ...]:
    rows = []
    for item in raw:
        lo, hi = float(item["eur_per_tonne_min"]), float(item["eur_per_tonne_max"])
        if lo > hi:
            raise ValueError(f"cost range min>max for {item.get('material')!r}")
        rows.append(
            CostRangeRow(
                material=str(item["material"]),
                classes=tuple(str(c) for c in item.get("classes", [])),
                eur_per_tonne_min=lo,
                eur_per_tonne_max=hi,
                confidence=_require_confidence(item["confidence"], f"cost {item['material']}"),
                note=item.get("note"),
            )
        )
    return tuple(rows)


def _parse_densities(raw: list[dict[str, Any]]) -> tuple[DensityRow, ...]:
    rows = []
    for item in raw:
        lo = item.get("t_per_m3_min")
        hi = item.get("t_per_m3_max")
        lo_f, hi_f = (float(lo), float(hi)) if lo is not None and hi is not None else (None, None)
        if lo_f is not None and hi_f is not None and lo_f > hi_f:
            raise ValueError(f"density min>max for {item.get('material')!r}")
        rows.append(
            DensityRow(
                material=str(item["material"]),
                t_per_m3_min=lo_f,
                t_per_m3_max=hi_f,
                confidence=_require_confidence(item["confidence"], f"density {item['material']}"),
                note=item.get("note"),
            )
        )
    return tuple(rows)


def _parse_registers(raw: list[dict[str, Any]]) -> tuple[FacilityRegisterRow, ...]:
    rows = []
    for item in raw:
        if "name" not in item or "url" not in item:
            raise ValueError(f"facility register row needs name + url: {item!r}")
        rows.append(
            FacilityRegisterRow(
                name=str(item["name"]),
                jurisdiction=str(item.get("jurisdiction", "")),
                facility_types=tuple(str(t) for t in item.get("facility_types", [])),
                url=str(item["url"]),
                currency=str(item.get("currency", "UNKNOWN")),
                confidence=_require_confidence(
                    item.get("confidence", "MEDIUM"), f"register {item['name']}"
                ),
                note=item.get("note"),
            )
        )
    return tuple(rows)


def parse_corpus(raw: dict[str, Any]) -> Corpus:
    """Parse + validate an already-loaded YAML mapping into a :class:`Corpus`."""
    if "classes" not in raw or "regulations" not in raw:
        raise ValueError("corpus requires 'regulations' and 'classes' (KB §7 required keys)")
    return Corpus(
        version=str(raw.get("version", "?")),
        source=raw.get("source"),
        regulations=_parse_regulations(raw["regulations"]),
        classes=_parse_classes(raw["classes"]),
        synonyms=_parse_synonyms(raw.get("synonyms", [])),
        canonical_class_map={str(k): str(v) for k, v in raw.get("canonical_class_map", {}).items()},
        cost_ranges=_parse_cost_ranges(raw.get("cost_ranges", [])),
        densities=_parse_densities(raw.get("densities", [])),
        facility_registers=_parse_registers(raw.get("facility_registers", [])),
    )


def load_corpus() -> Corpus:
    """Load + validate the committed corpus YAML."""
    text = (
        resources.files("domains.construction.domain_knowledge")
        .joinpath(_CORPUS_RESOURCE)
        .read_text(encoding="utf-8")
    )
    return parse_corpus(yaml.safe_load(text))


__all__ = [
    "CONFIDENCE_TAGS",
    "DEFAULT_CORPUS_MARKET",
    "MARKET_TAGS",
    "ClassRow",
    "Corpus",
    "CostRangeRow",
    "DensityRow",
    "FacilityRegisterRow",
    "RegulationRow",
    "SynonymRow",
    "load_corpus",
    "parse_corpus",
]
