"""Ingestion governance (ARCHITECTURE_v3.1 D3, WS-2).

The D3 pipeline: parse (upstream — the existing ONLV/GAEB adapter produces
PositionInputs) -> dedupe -> unit-normalize -> valorize (index-adjust to
today; index source = Austrian Baupreisindex, quarterly table — a
REPRESENTATIVE SEED pending the verified Statistik Austria dataset; override
with CERTUS_BPI_CSV) -> provenance -> quality flags -> embed -> vault.

Trust rules (P2): provenance is REQUIRED (an input without source/doc is
rejected, not silently ingested); uncertain duplicates are kept AND flagged,
never guessed (matches the repo-wide dedup philosophy); every adjustment is
recorded on the record — as the quality tag naming WHICH index quarter the
valorization targeted (``valorized:bpi-YYYYqN``), as the honest no-coverage
marker (``valorized:none``) when a price predates the table and stays
unadjusted (report-not-fail: never silently factor 1.0), AND as a structured
provenance stamp (``provenance["valorization"]`` = index_series, base_period,
quarter, factor, applied_at).

To refresh the index, replace the packaged CSV or set ``CERTUS_BPI_CSV``; the
next ingest valorizes against it. Ingestion never fails
when the table is missing a row: the record stays un-valorized with a clear
reason tag, and a stale table (>1 quarter past its last entry) raises the
``index_stale:*`` warning flag the UI can show.
"""

from __future__ import annotations

import csv as _csv
import os
import uuid
from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from importlib import resources
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import yaml
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from db.models.vault import VaultRecord
from domains.construction.parser_onlv.extensions.unit_conversion import (
    convert_price,
    convertible,
    normalize_unit,
)
from domains.construction.vault.embedding import embed_text


@dataclass(frozen=True)
class Provenance:
    """Where a price came from (P2: every price has provenance)."""

    source: str  # e.g. "own_lv", "supplier_reply", "gaeb_file"
    doc: str  # document reference (filename / GAEB id)
    page: int | None = None
    line: int | None = None

    def to_dict(self) -> dict:
        return {"source": self.source, "doc": self.doc, "page": self.page, "line": self.line}


@dataclass(frozen=True)
class ValorizationStamp:
    """Structured provenance of ONE index adjustment (C2).

    Stored on the record under ``provenance["valorization"]`` next to the
    quality tag — the tag names the quarter for humans/chips, the stamp
    carries the full replayable truth: which series, which base period,
    which quarter the factor used, the factor itself and when it applied.
    """

    index_series: str  # e.g. "statistik.at/bpi-hoch-tiefbau-gesamt"
    base_period: str | None  # e.g. "2020=100" (None: operator CSV, base unknown)
    quarter: str  # the index vintage the factor used, e.g. "2026q2"
    factor: float
    applied_at: date

    def to_dict(self) -> dict:
        return {
            "index_series": self.index_series,
            "base_period": self.base_period,
            "quarter": self.quarter,
            "factor": self.factor,
            "applied_at": self.applied_at.isoformat(),
        }


@dataclass
class PositionInput:
    """A parsed position on its way into the vault (D3 input shape)."""

    position_text: str
    gaeb_code: str | None
    unit: str
    price_raw: Decimal | float | str
    date: date
    provenance: Provenance
    supplier: str | None = None
    project: str | None = None


class ValorizationIndex(Protocol):
    """Index source for valorization (D3: decided = Baupreisindex).

    The protocol stays open on purpose — BpiIndex is the shipped default,
    alternative sources (supplier price deflators, region indices) can slot
    in. Implementations that can name their adjustment provenance should
    also expose ``provenance_tag(from_date, to_date) -> str`` (see
    ``_ProvenanceTagged``); ``Valorizer`` falls back to ``valorized:custom``
    for sources that cannot.
    """

    def factor(self, from_date: date, to_date: date) -> float: ...


@runtime_checkable
class _ProvenanceTagged(Protocol):
    """An index source that can name the index vintage its factor used."""

    def provenance_tag(self, from_date: date, to_date: date) -> str: ...


@runtime_checkable
class _StaleAware(Protocol):
    """An index source that can warn when its table lags the target date."""

    def staleness_flag(self, to_date: date) -> str | None: ...


class StaticIndex:
    """Identity stub (flat factor 1.0 unless overridden) — back-compat only.

    Production default is :class:`BpiIndex`; StaticIndex remains for tests
    and as an explicit "no index adjustment" choice. Its provenance tag
    stays ``valorized:stub`` — honest, because it IS the stub.
    """

    def __init__(self, factor: float = 1.0) -> None:
        self._factor = factor

    def factor(self, from_date: date, to_date: date) -> float:
        return self._factor

    def provenance_tag(self, from_date: date, to_date: date) -> str:
        return "valorized:stub"


_BPI_YAML_RESOURCE = "data/price_index.yaml"
_BPI_CSV_RESOURCE = "data/price_index_official.csv"
_BPI_CSV_ENV = "CERTUS_BPI_CSV"


def _validate_bpi_table(raw: Mapping[Any, Any], *, origin: str) -> dict[int, dict[int, float]]:
    """Validate a raw ``{year: {quarter: index}}`` mapping — fail loud (P2)."""
    if not isinstance(raw, Mapping) or not raw:
        raise ValueError(f"{origin}: expected a non-empty {{year: {{quarter: index}}}} mapping")
    table: dict[int, dict[int, float]] = {}
    for year, quarters in raw.items():
        try:
            y = int(year)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{origin}: bad year key {year!r}") from exc
        if not 1900 <= y <= 2999:
            raise ValueError(f"{origin}: implausible year {y}")
        if not isinstance(quarters, Mapping) or not quarters:
            raise ValueError(f"{origin}: year {y} must map quarters (1-4) to index values")
        for quarter, value in quarters.items():
            try:
                q = int(quarter)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{origin}: bad quarter key {quarter!r} in year {y}") from exc
            if not 1 <= q <= 4:
                raise ValueError(f"{origin}: quarter {q} outside 1..4 (year {y})")
            if q in table.get(y, {}):
                raise ValueError(f"{origin}: duplicate entry {y}Q{q}")
            try:
                v = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{origin}: index for {y}Q{q} is not a number: {value!r}") from exc
            if v <= 0:
                raise ValueError(f"{origin}: index for {y}Q{q} must be > 0, got {v}")
            table.setdefault(y, {})[q] = v
    return table


def bpi_table_from_yaml(path: Path) -> dict[int, dict[int, float]]:
    """Load + validate a BPI table from YAML (``{year: {quarter: index}}``)."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return _validate_bpi_table(raw, origin=str(path))


def bpi_table_from_csv(path: Path) -> dict[int, dict[int, float]]:
    """Load + validate a BPI table from CSV (columns: year,quarter,index).

    The override format for real Statistik Austria data (``CERTUS_BPI_CSV``).
    Malformed rows fail loud with file + line context (P2: never guess).
    """
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = _csv.DictReader(fh)
        header = [f.strip().lower() if f else "" for f in (reader.fieldnames or [])]
        missing = {"year", "quarter", "index"} - set(header)
        if missing:
            raise ValueError(f"{path}: CSV header missing column(s) {sorted(missing)}")
        table: dict[int, dict[int, float]] = {}
        seen: set[tuple[int, int]] = set()
        for lineno, row in enumerate(reader, start=2):
            cells = {
                (k or "").strip().lower(): (v or "").strip()
                for k, v in row.items()
                if k is not None
            }
            try:
                year = int(cells["year"])
                quarter = int(cells["quarter"])
                index = float(cells["index"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path}: line {lineno}: malformed row ({exc})") from exc
            if not 1 <= quarter <= 4:
                raise ValueError(f"{path}: line {lineno}: quarter {quarter} outside 1..4")
            if index <= 0:
                raise ValueError(f"{path}: line {lineno}: index must be > 0, got {index}")
            if (year, quarter) in seen:
                raise ValueError(f"{path}: line {lineno}: duplicate entry {year}Q{quarter}")
            seen.add((year, quarter))
            table.setdefault(year, {})[quarter] = index
    if not table:
        raise ValueError(f"{path}: no data rows")
    return table


def _bpi_seed_table() -> dict[int, dict[int, float]]:
    """The committed seed table (data/price_index.yaml), validated."""
    text = (
        resources.files("domains.construction.vault")
        .joinpath(_BPI_YAML_RESOURCE)
        .read_text("utf-8")
    )
    raw = yaml.safe_load(text)
    return _validate_bpi_table(raw, origin=f"domains.construction.vault/{_BPI_YAML_RESOURCE}")


def _bpi_official_table() -> dict[int, dict[int, float]] | None:
    """The OFFICIAL Statistik Austria series (data/price_index_official.csv).

    Chained Hoch- und Tiefbau gesamt index (2020=100), downloaded from
    statistik.at/fileadmin/pages/196/Entwicklung_BPI_Gesamt.ods (2026-09-11,
    Basis-2025 revision; Q2 2026 = 130.2, +4.9% YoY vs Q2 2025 = 124.1).
    Returns None if the packaged file is absent (seed fallback).
    """
    resource = resources.files("domains.construction.vault").joinpath(_BPI_CSV_RESOURCE)
    if not resource.is_file():
        return None
    with resources.as_file(resource) as path:
        return bpi_table_from_csv(path)


def _bpi_default_source() -> tuple[dict[int, dict[int, float]], str, str | None]:
    """Active table + its identity ``(table, index_series, base_period)``.

    Env override > packaged official CSV > representative seed (loud). The
    identity rides along so every adjustment can name its data honestly.
    """
    csv_path = os.environ.get(_BPI_CSV_ENV)
    if csv_path:
        return bpi_table_from_csv(Path(csv_path)), "operator-csv", None
    official = _bpi_official_table()
    if official is not None:
        return official, "statistik.at/bpi-hoch-tiefbau-gesamt", "2020=100"
    return _bpi_seed_table(), "representative-seed", "2021q1=100"


def _bpi_default_table() -> dict[int, dict[int, float]]:
    """Back-compat wrapper."""
    return _bpi_default_source()[0]


class BpiIndex:
    """Austrian Baupreisindex (BPI), quarterly — the real D3 index source.

    Data: the OFFICIAL Statistik Austria chained series
    (``data/price_index_official.csv``, Hoch- und Tiefbau gesamt, 2020=100 —
    repackaged quarterly from the published ODS) or — when ``CERTUS_BPI_CSV``
    is set — an operator-supplied CSV with quarterly values (columns
    ``year,quarter,index``). Falls back to the representative seed table
    (``data/price_index.yaml``) only if the official CSV is absent.

    Math: ``factor(from, to) = index(to_quarter) / index(from_quarter)``.
    A quarter missing from the table falls back to the nearest EARLIER
    quarter (hold-last); a date before the first entry has no coverage —
    factor 1.0 (no adjustment) and ``has_coverage`` False, so callers can
    detect and flag it honestly.

    Identity + honesty: every instance names its ``index_series`` and
    ``base_period`` (for the structured adjustment stamp), exposes
    ``stamp(...)`` for the replayable provenance dict and ``staleness_flag``
    when the table is more than one quarter past the target date (the
    quarterly published series lags ~40 days — one held quarter is normal,
    two is a stale table the UI must warn about).
    """

    #: Canonical name of the shipped OFFICIAL series (tests pin this).
    OFFICIAL_SERIES = "statistik.at/bpi-hoch-tiefbau-gesamt"

    def __init__(
        self,
        table: Mapping[int, Mapping[int, float]] | None = None,
        *,
        series: str | None = None,
        base_period: str | None = None,
    ) -> None:
        if table is None:
            table, default_series, default_base = _bpi_default_source()
            series = series or default_series
            base_period = base_period or default_base
        self._series = series or "custom-table"
        self._base_period = base_period
        self._table = _validate_bpi_table(table, origin="BpiIndex(table=...)")
        entries = sorted(
            (y, q, v) for y, quarters in self._table.items() for q, v in quarters.items()
        )
        self._keys = [(y, q) for y, q, _ in entries]
        self._starts = [date(y, 3 * (q - 1) + 1, 1) for y, q, _ in entries]
        self._values = [v for _, _, v in entries]

    @property
    def index_series(self) -> str:
        """Which data this index is (stamped onto every adjustment)."""
        return self._series

    @property
    def base_period(self) -> str | None:
        """The series' index base, e.g. "2020=100" (None: unknown)."""
        return self._base_period

    def has_coverage(self, d: date) -> bool:
        """True iff ``d`` is at or after the first entry (adjustable)."""
        return bool(self._starts) and d >= self._starts[0]

    def _lookup(self, d: date) -> int | None:
        """Entry index of the nearest quarter at or before ``d`` (None: too early)."""
        i = bisect_right(self._starts, d) - 1
        return i if i >= 0 else None

    def factor(self, from_date: date, to_date: date) -> float:
        i = self._lookup(from_date)
        if i is None:  # price predates the table: no adjustment (honest)
            return 1.0
        j = self._lookup(to_date)
        if j is None:
            return 1.0
        return self._values[j] / self._values[i]

    def provenance_tag(self, from_date: date, to_date: date) -> str:
        """Quality tag for the adjustment: target quarter, or honest no-op.

        The tag names the TO quarter — the record's own ``date`` column
        already pins the price vintage, so the tag records the non-derivable
        half of the ratio (which index vintage "today" was mapped to).
        """
        if not self.has_coverage(from_date):
            return "valorized:none"
        j = self._lookup(to_date)
        if j is None:
            return "valorized:none"
        y, q = self._keys[j]
        return f"valorized:bpi-{y}q{q}"

    def stamp(self, from_date: date, to_date: date, applied_at: date) -> ValorizationStamp | None:
        """Structured provenance of the adjustment this index would apply.

        None when there is NO coverage (nothing was applied — the honest
        ``valorized:none`` path); otherwise it names the series, the base
        period, the TO quarter actually used (hold-last included) and the
        exact factor — the replayable truth behind the quality tag.
        """
        i = self._lookup(from_date)
        if i is None:
            return None
        j = self._lookup(to_date)
        if j is None:
            return None
        y, q = self._keys[j]
        return ValorizationStamp(
            index_series=self._series,
            base_period=self._base_period,
            quarter=f"{y}q{q}",
            factor=self._values[j] / self._values[i],
            applied_at=applied_at,
        )

    def staleness_flag(self, to_date: date) -> str | None:
        """``index_stale:<last-quarter>`` when ``to_date`` runs >1 quarter past.

        The quarterly published series lags ~40 days, so ONE held quarter is
        the normal fresh state; TWO+ held quarters mean the table is stale
        and the applied factor must carry a warning the UI can show.
        """
        last_y, last_q = self._keys[-1]
        latest_index = last_y * 4 + (last_q - 1)
        to_index = to_date.year * 4 + (to_date.month - 1) // 3
        if to_index > latest_index + 1:
            return f"index_stale:{last_y}q{last_q}"
        return None


@runtime_checkable
class _Stamper(Protocol):
    """An index source that can stamp the structured adjustment provenance."""

    def stamp(
        self, from_date: date, to_date: date, applied_at: date
    ) -> ValorizationStamp | None: ...


@dataclass(frozen=True)
class ValorizationOutcome:
    """One valorize step, whole truth: price + tag + stamp + staleness."""

    price: Decimal
    tag: str
    stamp: ValorizationStamp | None = None
    stale_flag: str | None = None


class Valorizer:
    """D3 ``valorize`` step: index-adjust a past price to today (BpiIndex)."""

    def __init__(self, index: ValorizationIndex | None = None) -> None:
        self.index = index or BpiIndex()

    def provenance_tag(self, from_date: date, to_date: date) -> str:
        """Honest provenance tag for the adjustment this index performs."""
        if isinstance(self.index, _ProvenanceTagged):
            return self.index.provenance_tag(from_date, to_date)
        return "valorized:custom"

    def stamp(self, from_date: date, to_date: date, applied_at: date) -> ValorizationStamp | None:
        """Structured adjustment provenance (None: index cannot stamp / no coverage)."""
        if isinstance(self.index, _Stamper):
            return self.index.stamp(from_date, to_date, applied_at)
        return None

    def staleness_flag(self, to_date: date) -> str | None:
        """Warning flag when the index table lags ``to_date`` (None: fresh/unknown)."""
        if isinstance(self.index, _StaleAware):
            return self.index.staleness_flag(to_date)
        return None

    def outcome(
        self,
        price_raw: Decimal,
        from_date: date,
        to_date: date | None = None,
        *,
        applied_at: date | None = None,
    ) -> ValorizationOutcome:
        """Price + tag + stamp + staleness in ONE pass (the C2 contract)."""
        to_date = to_date or date.today()
        applied_at = applied_at or to_date
        factor = self.index.factor(from_date, to_date)
        price = (price_raw * Decimal(str(factor))).quantize(Decimal("0.0001"))
        return ValorizationOutcome(
            price=price,
            tag=self.provenance_tag(from_date, to_date),
            stamp=self.stamp(from_date, to_date, applied_at),
            stale_flag=self.staleness_flag(to_date),
        )

    def valorize_with_tag(
        self, price_raw: Decimal, from_date: date, to_date: date | None = None
    ) -> tuple[Decimal, str]:
        """Valorized price AND its provenance tag (one adjustment, one truth)."""
        out = self.outcome(price_raw, from_date, to_date)
        return out.price, out.tag

    def valorize(self, price_raw: Decimal, from_date: date, to_date: date | None = None) -> Decimal:
        return self.outcome(price_raw, from_date, to_date).price


@dataclass
class IngestReport:
    """Outcome counters + per-record quality flags (D3 quality gate)."""

    ingested: int = 0
    duplicates_skipped: int = 0
    flagged: int = 0
    #: Records left UN-valorized (``valorized:none`` — no index coverage for
    #: their date). Report-not-fail: the pipeline never aborts on index gaps.
    unvalorized: int = 0
    quality_flags: list[list[str]] = field(default_factory=list)

    def add_flags(self, flags: list[str]) -> None:
        self.quality_flags.append(flags)
        if flags:
            self.flagged += 1


#: Fuzzy-duplicate threshold on normalized text (kept AND flagged, never
#: silently dropped — the repo dedup philosophy from core/data_ingestion).
_FUZZY_DUPLICATE_RATIO = 95.0

#: Batch outlier bounds for the per-unit price vs the batch median.
_OUTLIER_HIGH = Decimal(5)
_OUTLIER_LOW = Decimal("0.2")


def _price_decimal(value: Decimal | float | str) -> Decimal:
    return Decimal(str(value))


def _normalized_text_key(position_text: str) -> str:
    return " ".join(position_text.lower().split())


def quality_flags_for(inputs: list[PositionInput]) -> list[list[str]]:
    """Batch quality pass (D3): completeness, units, price sanity, outliers."""
    per_input_flags: list[list[str]] = []
    unit_prices: list[Decimal | None] = []
    for inp in inputs:
        flags: list[str] = []
        if not inp.gaeb_code:
            flags.append("missing_gaeb_code")
        if normalize_unit(inp.unit) is None:
            flags.append("unit_unknown")
        price = _price_decimal(inp.price_raw)
        if price <= 0:
            flags.append("price_non_positive")
        unit_prices.append(price if normalize_unit(inp.unit) else None)
        per_input_flags.append(flags)

    known = [p for p in unit_prices if p is not None]
    if known:
        ordered = sorted(known)
        mid = ordered[len(ordered) // 2]
        median = mid if len(ordered) % 2 == 1 else (ordered[len(ordered) // 2 - 1] + mid) / 2
        if median > 0:
            for i, flags in enumerate(per_input_flags):
                candidate = unit_prices[i]
                if candidate is None or candidate <= 0:
                    continue
                if candidate >= median * _OUTLIER_HIGH or candidate <= median * _OUTLIER_LOW:
                    flags.append("price_outlier")
    return per_input_flags


def ingest_positions(
    session: Session,
    org_id: str,
    inputs: list[PositionInput],
    *,
    valorizer: Valorizer | None = None,
    embedder: Any = embed_text,
    today: date | None = None,
) -> IngestReport:
    """Run the D3 pipeline over a batch and persist vault records."""
    org_id_uuid = uuid.UUID(str(org_id))
    valorizer = valorizer or Valorizer()
    today = today or date.today()
    report = IngestReport()
    flags_per_input = quality_flags_for(inputs)

    seen_exact: set[tuple[str, str, str]] = set()
    seen_texts: list[str] = []

    for inp, flags in zip(inputs, flags_per_input, strict=True):
        text_key = _normalized_text_key(inp.position_text)
        exact_key = (inp.gaeb_code or "", text_key, normalize_unit(inp.unit) or inp.unit)
        if exact_key in seen_exact:
            report.duplicates_skipped += 1
            continue
        fuzzy_hit = any(fuzz.ratio(text_key, prev) >= _FUZZY_DUPLICATE_RATIO for prev in seen_texts)
        seen_exact.add(exact_key)
        seen_texts.append(text_key)
        if fuzzy_hit:
            flags.append("possible_duplicate")  # kept AND flagged, never guessed

        canonical = normalize_unit(inp.unit)
        price = _price_decimal(inp.price_raw)
        if canonical and convertible(inp.unit, canonical):
            converted = convert_price(price, inp.unit, canonical)
            if converted is not None:
                price = converted
        out = valorizer.outcome(price, inp.date, today, applied_at=today)
        flags.append(out.tag)  # honest provenance: bpi quarter used, or "valorized:none"
        if out.tag == "valorized:none":
            report.unvalorized += 1  # report-not-fail: no index coverage for this date
        if out.stale_flag:
            flags.append(out.stale_flag)  # table lags the target date — warn the UI

        provenance = inp.provenance.to_dict()
        if out.stamp is not None:
            # Structured adjustment provenance: series, base period, quarter,
            # factor, applied_at (the replayable truth behind the tag).
            provenance["valorization"] = out.stamp.to_dict()

        record = VaultRecord(
            org_id=org_id_uuid,
            position_text=inp.position_text,
            gaeb_code=inp.gaeb_code,
            unit=canonical or inp.unit,
            price_raw=_price_decimal(inp.price_raw),
            price_valorized=out.price,
            date=inp.date,
            supplier=inp.supplier,
            project=inp.project,
            provenance=provenance,
            quality=flags,
            embedding=embedder(inp.position_text),
        )
        session.add(record)
        report.ingested += 1
        report.add_flags(flags)
    session.flush()
    return report


__all__ = [
    "BpiIndex",
    "IngestReport",
    "PositionInput",
    "Provenance",
    "StaticIndex",
    "ValorizationIndex",
    "ValorizationOutcome",
    "ValorizationStamp",
    "Valorizer",
    "bpi_table_from_csv",
    "bpi_table_from_yaml",
    "ingest_positions",
    "quality_flags_for",
]
