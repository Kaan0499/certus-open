"""Loader + seeder for the standard-text reference fixture (Wave 1).

The packaged fixture (``datasets/pricing_reference/example_wall_chases.json``)
is freely INVENTED example data: a handful of positions, each with an attribute
grammar (dimension -> value list). The dimension names are up to the fixture.
From the grammar this module derives a representative canonical description per
position (first value of each descriptive dimension) that serves as the
suggestion text the human confirms downstream.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from db.models.pricing_reference import StlbText

#: Repo root (this file lives at <root>/domains/construction/stlb/loader.py).
REPO_ROOT = Path(__file__).resolve().parents[3]

#: Default seed fixture: invented wall-chase examples; pass a path for your own data.
DEFAULT_FIXTURE = REPO_ROOT / "datasets" / "pricing_reference" / "example_wall_chases.json"

#: Dimensions kept OUT of the derived description: ``hinweis`` values are side
#: notes, not part of the work described. They stay part of the matcher's
#: lexical surface (matcher.py).
DESCRIPTION_EXCLUDED_DIMENSIONS = frozenset({"hinweis"})


@dataclass(frozen=True)
class StlbTextDef:
    """One reference position described by an attribute grammar.

    ``source``/``trade_area`` come from the fixture top level and are carried
    on every def so the seeder can key rows by (stlb_code, source) and fill
    the ``stlb_texts.trade_area`` column.
    """

    stlb_code: str
    short: str
    unit_default: str
    keywords: tuple[str, ...]
    attributes: dict[str, list[str]] = field(default_factory=dict)
    source: str = "EXAMPLE"
    trade_area: str | None = None

    @property
    def canonical_description(self) -> str:
        """Derived representative text (first value of each grammar dimension)."""
        return derive_canonical_description(self.short, self.attributes)


def derive_canonical_description(short: str, attributes: dict[str, list[str]]) -> str:
    """Assemble ``short`` + first value of each dimension into one text.

    Dimensions are read in fixture order. Example (EX-W-01): "Leitungsschlitz
    in Innenwand, mit Nutfräse, für Elektrokabel, offen lassen". A leading
    prepositional value ("in ...") attaches with a space; every further
    dimension joins with ", ".
    """
    parts: list[str] = []
    for dim, values in attributes.items():
        if dim in DESCRIPTION_EXCLUDED_DIMENSIONS:
            continue
        if not values:
            continue
        first = str(values[0]).strip()
        if first:
            parts.append(first)
    if not parts:
        return short
    head, *rest = parts
    description = f"{short} {head}" if head.lower().startswith("in ") else f"{short}, {head}"
    for part in rest:
        description = f"{description}, {part}"
    return description


class StlbLoader:
    """Loads the seed fixture into validated :class:`StlbTextDef` rows."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_FIXTURE

    @staticmethod
    def load_fixture(path: Path | None = None) -> list[StlbTextDef]:
        """Read the fixture JSON -> validated defs (one per position)."""
        fixture_path = Path(path) if path is not None else DEFAULT_FIXTURE
        raw = json.loads(fixture_path.read_text(encoding="utf-8"))
        source = str(raw.get("source") or "EXAMPLE")
        trade_area = raw.get("trade_area")
        defs: list[StlbTextDef] = []
        for pos in raw.get("positions", []):
            stlb_code = str(pos.get("stlb_code") or "").strip()
            short = str(pos.get("short") or "").strip()
            keywords = tuple(str(k).strip() for k in pos.get("keywords", []) if str(k).strip())
            if not stlb_code or not short:
                raise ValueError(f"{fixture_path.name}: position without stlb_code/short: {pos!r}")
            if not keywords:
                raise ValueError(f"{fixture_path.name}: {stlb_code} has no keywords")
            defs.append(
                StlbTextDef(
                    stlb_code=stlb_code,
                    short=short,
                    unit_default=str(pos.get("unit_default") or "").strip(),
                    keywords=keywords,
                    attributes={
                        str(dim): [str(v) for v in vals]
                        for dim, vals in (pos.get("attributes") or {}).items()
                    },
                    source=source,
                    trade_area=str(trade_area) if trade_area else None,
                )
            )
        return defs


#: Module-level convenience alias (the loader class is the canonical entry).
load_fixture = StlbLoader.load_fixture


def seed_reference_table(
    session: Session,
    defs: list[StlbTextDef] | None = None,
) -> tuple[int, int]:
    """Upsert the defs into the GLOBAL ``stlb_texts`` table (idempotent).

    Matched by the natural key (stlb_code, source): existing rows are skipped
    (not duplicated, not refreshed — the fixture is versioned, not drifted),
    new rows are inserted with the derived canonical description, keywords and
    attributes as JSONB. Flushes but does NOT commit — the caller owns the
    transaction. Returns (inserted, skipped).
    """
    defs = defs if defs is not None else load_fixture()
    existing = {(row.stlb_code, row.source): row for row in session.query(StlbText).all()}
    inserted = 0
    skipped = 0
    for definition in defs:
        key = (definition.stlb_code, definition.source)
        if key in existing:
            skipped += 1
            continue
        session.add(
            StlbText(
                stlb_code=definition.stlb_code,
                trade_area=definition.trade_area,
                description=definition.canonical_description,
                unit=definition.unit_default or None,
                keywords=list(definition.keywords),
                attributes=dict(definition.attributes),
                source=definition.source,
            )
        )
        inserted += 1
    session.flush()
    return inserted, skipped


__all__ = [
    "DEFAULT_FIXTURE",
    "DESCRIPTION_EXCLUDED_DIMENSIONS",
    "REPO_ROOT",
    "StlbLoader",
    "StlbTextDef",
    "derive_canonical_description",
    "load_fixture",
    "seed_reference_table",
]
