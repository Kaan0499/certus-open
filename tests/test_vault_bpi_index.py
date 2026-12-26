"""BpiIndex tests: the real D3 valorization index source (ARCHITECTURE_v3.1).

Golden arithmetic against the OFFICIAL Statistik Austria chained series
(data/price_index_official.csv, Hoch- und Tiefbau gesamt, 2020=100) — the
goldens are quarter ratios of that table, honest no-coverage behavior, the
CERTUS_BPI_CSV override (valid + malformed) and the Valorizer default
decision (D3: BpiIndex, not the identity stub).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from db.models.vault import VaultRecord
from domains.construction.vault.ingestion import (
    BpiIndex,
    PositionInput,
    Provenance,
    StaticIndex,
    Valorizer,
    ingest_positions,
)
from domains.construction.vault.repository import VaultRepository

_TODAY = date(2026, 9, 7)  # holds at 2026Q2 in the official series (130.2)


def _inp(price: str = "80", day: tuple[int, int, int] = (2022, 3, 15)) -> PositionInput:
    return PositionInput(
        position_text="Bauschutt BM-1 abfahren",
        gaeb_code="00.01.01.P1",
        unit="t",
        price_raw=price,
        date=date(*day),
        provenance=Provenance(source="own_lv", doc="lv.xlsx", page=1, line=1),
    )


def test_factor_is_quarter_ratio() -> None:
    """factor = index(to_quarter) / index(from_quarter) — pure table math."""
    idx = BpiIndex()
    # 2022-03-15 -> 2022Q1 (110.8); 2026-09-07 -> 2026Q2 (130.2, hold-last)
    assert idx.factor(date(2022, 3, 15), _TODAY) == pytest.approx(130.2 / 110.8)


def test_golden_valorized_price_worked_example() -> None:
    """80 EUR priced on 2022-03-15, valorized to 2026-09-07: 94.0072.

    factor = 130.2 (2026Q2) / 110.8 (2022Q1) = 1.1750902...; 80 * factor.
    """
    out = Valorizer().valorize(Decimal(80), date(2022, 3, 15), _TODAY)
    assert out == Decimal("94.0072")


def test_missing_quarter_falls_back_to_nearest_earlier() -> None:
    """A date in a quarter the table lacks uses the nearest EARLIER quarter."""
    idx = BpiIndex({2024: {1: 100.0, 3: 110.0}})  # Q2 missing
    assert idx.has_coverage(date(2024, 2, 1))
    assert idx.factor(date(2024, 2, 1), date(2024, 12, 31)) == pytest.approx(110.0 / 100.0)


def test_no_coverage_factor_one_and_has_coverage_false() -> None:
    """Dates before the first entry: no adjustment, detectable via has_coverage."""
    idx = BpiIndex()
    early = date(2019, 6, 15)
    assert idx.has_coverage(early) is False
    assert idx.factor(early, _TODAY) == 1.0


def test_provenance_tag_names_target_quarter_or_none() -> None:
    """Covered -> valorized:bpi-<to-quarter>; uncovered -> valorized:none.

    The default table is the OFFICIAL Statistik Austria chained series
    (data/price_index_official.csv), which currently ends at 2026Q2 — dates
    beyond it hold-last to the latest known quarter (Q2 2026).
    """
    idx = BpiIndex()
    assert idx.provenance_tag(date(2022, 3, 15), _TODAY) == "valorized:bpi-2026q2"
    assert idx.provenance_tag(date(2019, 6, 15), _TODAY) == "valorized:none"


def test_valorizer_default_is_bpi_index() -> None:
    """D3 decision landed: the default index source is BpiIndex, not the stub."""
    assert isinstance(Valorizer().index, BpiIndex)
    # back-compat: StaticIndex stays available and stays the identity stub
    assert Valorizer(StaticIndex()).valorize(Decimal(80), date(2022, 3, 15), _TODAY) == Decimal(
        "80.0000"
    )
    assert Valorizer(StaticIndex()).provenance_tag(date(2022, 3, 15), _TODAY) == "valorized:stub"


def test_csv_override_loads_real_values(monkeypatch, tmp_path) -> None:
    """CERTUS_BPI_CSV replaces the seed table (columns year,quarter,index)."""
    csv = tmp_path / "bpi.csv"
    csv.write_text("year,quarter,index\n2024,1,100.0\n2024,2,105.0\n", encoding="utf-8")
    monkeypatch.setenv("CERTUS_BPI_CSV", str(csv))
    idx = BpiIndex()
    assert idx.has_coverage(date(2024, 1, 15))
    assert idx.factor(date(2024, 1, 15), date(2024, 6, 1)) == pytest.approx(1.05)
    assert idx.provenance_tag(date(2024, 1, 15), date(2024, 6, 1)) == "valorized:bpi-2024q2"


def test_csv_malformed_row_fails_loud(monkeypatch, tmp_path) -> None:
    """A non-numeric index value is a hard error with line context (P2)."""
    csv = tmp_path / "bpi.csv"
    csv.write_text("year,quarter,index\n2024,1,100.0\n2024,2,not-a-number\n", encoding="utf-8")
    monkeypatch.setenv("CERTUS_BPI_CSV", str(csv))
    with pytest.raises(ValueError, match=r"line 3.*not-a-number"):
        BpiIndex()


def test_csv_bad_quarter_fails_loud(monkeypatch, tmp_path) -> None:
    csv = tmp_path / "bpi.csv"
    csv.write_text("year,quarter,index\n2024,5,100.0\n", encoding="utf-8")
    monkeypatch.setenv("CERTUS_BPI_CSV", str(csv))
    with pytest.raises(ValueError, match=r"quarter 5 outside 1\.\.4"):
        BpiIndex()


def test_csv_duplicate_entry_fails_loud(monkeypatch, tmp_path) -> None:
    csv = tmp_path / "bpi.csv"
    csv.write_text("year,quarter,index\n2024,1,100.0\n2024,1,101.0\n", encoding="utf-8")
    monkeypatch.setenv("CERTUS_BPI_CSV", str(csv))
    with pytest.raises(ValueError, match="duplicate entry 2024Q1"):
        BpiIndex()


def test_csv_bad_header_fails_loud(monkeypatch, tmp_path) -> None:
    csv = tmp_path / "bpi.csv"
    csv.write_text("jahr,quartal,wert\n2024,1,100.0\n", encoding="utf-8")
    monkeypatch.setenv("CERTUS_BPI_CSV", str(csv))
    with pytest.raises(ValueError, match="missing column"):
        BpiIndex()


def test_ingest_tags_bpi_provenance(db_session, bootstrap_org) -> None:
    """The D3 ingestion path writes the honest bpi tag + the real factor."""
    report = ingest_positions(
        db_session, bootstrap_org, [_inp(price="80", day=(2022, 3, 15))], today=_TODAY
    )
    assert report.ingested == 1
    record = db_session.query(VaultRecord).one()
    assert record.price_raw == Decimal(80)
    assert record.price_valorized == Decimal("94.0072")
    assert "valorized:bpi-2026q2" in (record.quality or [])
    assert "valorized:stub" not in (record.quality or [])


def test_ingest_no_coverage_tags_valorized_none(db_session, bootstrap_org) -> None:
    """A price older than the table keeps factor 1.0 and is tagged honestly."""
    ingest_positions(db_session, bootstrap_org, [_inp(price="80", day=(2019, 6, 15))], today=_TODAY)
    record = db_session.query(VaultRecord).one()
    assert record.price_valorized == Decimal("80.0000")
    assert "valorized:none" in (record.quality or [])


# -- C2: structured provenance stamp + staleness + report-not-fail -------------


def test_stamp_names_series_base_quarter_factor() -> None:
    """The structured stamp: official series, base period, to-quarter, factor."""
    idx = BpiIndex()
    stamp = idx.stamp(date(2022, 3, 15), _TODAY, _TODAY)
    assert stamp is not None
    assert stamp.index_series == BpiIndex.OFFICIAL_SERIES
    assert stamp.base_period == "2020=100"
    assert stamp.quarter == "2026q2"
    assert stamp.factor == pytest.approx(130.2 / 110.8)
    assert stamp.applied_at == _TODAY
    assert stamp.to_dict() == {
        "index_series": BpiIndex.OFFICIAL_SERIES,
        "base_period": "2020=100",
        "quarter": "2026q2",
        "factor": stamp.factor,
        "applied_at": "2026-09-07",
    }


def test_stamp_is_none_without_coverage() -> None:
    """No index row for the price date => no stamp (nothing was applied)."""
    assert BpiIndex().stamp(date(2019, 6, 15), _TODAY, _TODAY) is None


def test_staleness_flag_one_held_quarter_is_fresh_two_is_stale() -> None:
    """~40-day publication lag: one held quarter normal, two => index_stale."""
    idx = BpiIndex()  # official series ends 2026Q2
    assert idx.staleness_flag(date(2026, 9, 13)) is None  # 2026Q3: one held quarter
    assert idx.staleness_flag(date(2026, 12, 1)) == "index_stale:2026q2"  # 2026Q4
    sparse = BpiIndex({2024: {1: 100.0}})
    assert sparse.staleness_flag(date(2025, 6, 1)) == "index_stale:2024q1"


def test_csv_override_stamp_names_operator_series(monkeypatch, tmp_path) -> None:
    """An operator CSV stamps 'operator-csv' with an unknown base period."""
    csv = tmp_path / "bpi.csv"
    csv.write_text("year,quarter,index\n2024,1,100.0\n2024,2,105.0\n", encoding="utf-8")
    monkeypatch.setenv("CERTUS_BPI_CSV", str(csv))
    stamp = BpiIndex().stamp(date(2024, 1, 15), date(2024, 6, 1), date(2024, 6, 1))
    assert stamp is not None
    assert stamp.index_series == "operator-csv"
    assert stamp.base_period is None
    assert stamp.quarter == "2024q2"
    assert stamp.factor == pytest.approx(1.05)


def test_ingest_stamps_valorization_provenance(db_session, bootstrap_org) -> None:
    """provenance['valorization'] = {series, base, quarter, factor, applied_at}."""
    report = ingest_positions(
        db_session, bootstrap_org, [_inp(price="80", day=(2022, 3, 15))], today=_TODAY
    )
    assert report.ingested == 1
    assert report.unvalorized == 0
    record = db_session.query(VaultRecord).one()
    stamp = (record.provenance or {})["valorization"]
    assert stamp["index_series"] == BpiIndex.OFFICIAL_SERIES
    assert stamp["base_period"] == "2020=100"
    assert stamp["quarter"] == "2026q2"
    assert stamp["factor"] == pytest.approx(130.2 / 110.8)
    assert stamp["applied_at"] == "2026-09-07"
    assert "valorized:stub" not in (record.quality or [])
    assert "valorized:none" not in (record.quality or [])


def test_ingest_no_coverage_unvalorized_reported_no_stamp(db_session, bootstrap_org) -> None:
    """No index row for the date: un-valorized + reason tag + counter, no raise."""
    report = ingest_positions(
        db_session, bootstrap_org, [_inp(price="80", day=(2019, 6, 15))], today=_TODAY
    )
    assert report.ingested == 1
    assert report.unvalorized == 1
    record = db_session.query(VaultRecord).one()
    assert record.price_valorized == Decimal("80.0000")
    assert "valorized:none" in (record.quality or [])
    assert "valorization" not in (record.provenance or {})


def test_ingest_stale_table_warns_but_still_valorizes(db_session, bootstrap_org) -> None:
    """Two held quarters: factor from the last known quarter + warning flag."""
    late = date(2026, 12, 15)  # 2026Q4 — the official table ends 2026Q2
    report = ingest_positions(
        db_session, bootstrap_org, [_inp(price="80", day=(2022, 3, 15))], today=late
    )
    record = db_session.query(VaultRecord).one()
    assert "valorized:bpi-2026q2" in (record.quality or [])
    assert "index_stale:2026q2" in (record.quality or [])
    assert (record.provenance or {})["valorization"]["quarter"] == "2026q2"
    assert report.unvalorized == 0


def test_stub_leaves_provenance_without_valorization_key(db_session, bootstrap_org) -> None:
    """StaticIndex back-compat: stub tag stays, no structured stamp (honest)."""
    ingest_positions(
        db_session,
        bootstrap_org,
        [_inp(price="80", day=(2022, 3, 15))],
        valorizer=Valorizer(StaticIndex()),
        today=_TODAY,
    )
    record = db_session.query(VaultRecord).one()
    assert "valorized:stub" in (record.quality or [])
    assert "valorization" not in (record.provenance or {})


def test_write_back_re_stamps_valorization_provenance(db_session, bootstrap_org) -> None:
    """D4 correction: the structured stamp is re-written from the CURRENT table.

    Cross-consistency, refresh-proof: exactly ONE valorized tag and the stamp's
    quarter must equal the tag's quarter; the stamp's factor must reconcile
    raw -> valorized. applied_at is the real write-back day.
    """
    ingest_positions(db_session, bootstrap_org, [_inp(price="80", day=(2022, 3, 15))], today=_TODAY)
    record = db_session.query(VaultRecord).one()
    repo = VaultRepository(db_session, bootstrap_org)
    repo.write_back(record.id, "corrected", "92", note="Nachkalkulation")
    stamp = (record.provenance or {})["valorization"]
    assert stamp["applied_at"] == date.today().isoformat()
    assert stamp["index_series"] == BpiIndex.OFFICIAL_SERIES
    tags = [q for q in (record.quality or []) if str(q).startswith("valorized:")]
    assert tags == [f"valorized:bpi-{stamp['quarter']}"]
    assert record.price_valorized == (Decimal(92) * Decimal(str(stamp["factor"]))).quantize(
        Decimal("0.0001")
    )
    assert "user-confirmed" in (record.quality or [])


def test_write_back_replaces_legacy_stub_tag(db_session, bootstrap_org) -> None:
    """A pre-C2 record tagged valorized:stub lands on exactly one real tag."""
    record = VaultRecord(
        org_id=uuid.UUID(str(bootstrap_org)),
        position_text="Bauschutt BM-1 abfahren",
        gaeb_code="00.01.01.P1",
        unit="t",
        price_raw=Decimal(80),
        date=date(2022, 3, 15),
        provenance={"source": "own_lv", "doc": "legacy.xlsx"},
        quality=["valorized:stub"],
    )
    repo = VaultRepository(db_session, bootstrap_org)
    repo.add(record)
    repo.write_back(record.id, "corrected", "92")
    tags = [q for q in (record.quality or []) if str(q).startswith("valorized:")]
    assert len(tags) == 1
    assert tags[0].startswith("valorized:bpi-")
    assert "user-confirmed" in (record.quality or [])
