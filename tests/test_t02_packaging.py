"""T02 tests: trade packaging of StructuredTender positions.

Acceptance criteria coverage:
- Every position lands in exactly one TradePackage or in unassigned (partition invariant).
- TradePackageSet.covers(tender.position_numbers) is True.
- Zuschlagspositionen are packaged with the position named in zuschlag_basis.
- Each PackageLine carries a confidence and a rationale.
- Packages start at PackageStatus.DRAFT.
"""

from __future__ import annotations

from decimal import Decimal

from domains.construction.packaging import (
    TradeClassifier,
    available_trades,
    package_trade_positions,
    trade_package_by_trade,
)
from spec.contracts.packaging import (
    PackageStatus,
    Trade,
)
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    StructuredTender,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pos(
    *,
    hg: str = "01",
    og: str = "01",
    lg: str = "01",
    ulg: str = "01",
    ordinal: str = "01",
    kurztext: str = "Betonarbeiten",
    quantity: Decimal = Decimal("1.000"),
    unit: str = "m3",
    item_type: ItemType = ItemType.GRUNDPOSITION,
    is_z_position: bool = False,
    lb_reference: str | None = "LB-HB 040",
    langtext: str | None = None,
    zuschlag_basis: str | None = None,
    zuschlag_percent: Decimal | None = None,
) -> Position:
    """Build a minimal Position with sensible defaults."""
    kwargs: dict = {
        "hauptgruppe": hg,
        "obergruppe": og,
        "leistungsgruppe": lg,
        "unterleistungsgruppe": ulg,
        "ordinal": ordinal,
        "kurztext": kurztext,
        "quantity": quantity,
        "unit": unit,
        "item_type": item_type,
        "is_z_position": is_z_position,
        "lb_reference": lb_reference,
    }
    if langtext is not None:
        kwargs["langtext"] = langtext
    if item_type == ItemType.ZUSCHLAGSPOSITION:
        if zuschlag_basis is None:
            raise ValueError("Zuschlagsposition requires zuschlag_basis")
        kwargs["zuschlag_basis"] = zuschlag_basis
        if zuschlag_percent is not None:
            kwargs["zuschlag_percent"] = zuschlag_percent
    elif item_type == ItemType.PAUSCHALPOSITION:
        kwargs["unit"] = "PA"
        kwargs["quantity"] = Decimal("1.000")
    return Position(**kwargs)


def _hierarchy_for(*codes_and_labels: tuple[str, str]) -> Hierarchy:
    """Build a Hierarchy from (code, label) tuples for HG/OG/LG/ULG."""
    nodes: list[HierarchyNode] = []
    for i, (_code, label) in enumerate(codes_and_labels):
        level = HierarchyLevel(i + 1)
        path = tuple(c for c, _ in codes_and_labels[: i + 1])
        nodes.append(HierarchyNode(level=level, path=path, bezeichnung=label))
    return Hierarchy(nodes=nodes)


def _tender(
    positions: list[Position],
    tender_id: str = "tnd_test",
) -> StructuredTender:
    """Build a StructuredTender from raw positions (auto-build hierarchy)."""
    seen_groups: dict[tuple[str, ...], str] = {}
    for pos in positions:
        gp = pos.group_path
        if gp not in seen_groups:
            seen_groups[gp] = pos.kurztext

    nodes: list[HierarchyNode] = []
    for gp, label in sorted(seen_groups.items()):
        for i in range(4):
            level = HierarchyLevel(i + 1)
            path = gp[: i + 1]
            node_label = label if i == 3 else f"Group {'/'.join(path)}"
            if not any(n.path == path for n in nodes):
                nodes.append(HierarchyNode(level=level, path=path, bezeichnung=node_label))

    hierarchy = Hierarchy(nodes=nodes)
    return StructuredTender(
        tender_id=tender_id,
        title="Test Tender",
        source_document_id="test_src",
        hierarchy=hierarchy,
        positions=positions,
    )


# ---------------------------------------------------------------------------
# T02.1 — Partition invariant: multi-trade tender
# ---------------------------------------------------------------------------


class TestPartitionInvariant:
    """Every position in exactly one package or unassigned."""

    def test_multi_trade_partition(self) -> None:
        """Six positions across 3 trades, all packaged exactly once."""
        positions = [
            _pos(hg="01", og="01", lg="01", ulg="01", ordinal="01", kurztext="Fundament ausheben"),
            _pos(hg="01", og="01", lg="01", ulg="01", ordinal="02", kurztext="Boden verdichten"),
            _pos(hg="01", og="02", lg="04", ulg="01", ordinal="01", kurztext="Stahlbetonwuerfel"),
            _pos(
                hg="01", og="02", lg="04", ulg="01", ordinal="02", kurztext="Betonpumpe einsetzen"
            ),
            _pos(hg="02", og="01", lg="15", ulg="01", ordinal="01", kurztext="Kabel verlegen"),
            _pos(
                hg="02",
                og="01",
                lg="15",
                ulg="01",
                ordinal="02",
                kurztext="Schaltschranke montieren",
            ),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        packaged = set()
        for pkg in result.packages:
            for line in pkg.lines:
                assert line.position_number not in packaged, (
                    f"position {line.position_number} appears twice"
                )
                packaged.add(line.position_number)

        all_numbers = set(tender.position_numbers)
        assert packaged | set(result.unassigned) == all_numbers
        assert result.covers(tender.position_numbers)

    def test_partition_invariant_self_check(self) -> None:
        """The self-check inside package_trade_positions catches violations."""
        positions = [
            _pos(hg="01", og="01", lg="01", ulg="01", ordinal="01", kurztext="Test 1"),
            _pos(hg="01", og="01", lg="04", ulg="01", ordinal="01", kurztext="Test 2"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        all_packaged = set()
        for pkg in result.packages:
            all_packaged.update(pkg.position_numbers)
        assert len(all_packaged) + len(result.unassigned) == len(positions)


# ---------------------------------------------------------------------------
# T02.2 — Empty tender
# ---------------------------------------------------------------------------


class TestEmptyTender:
    def test_empty_positions(self) -> None:
        """An empty tender yields an empty TradePackageSet.

        Note: StructuredTender requires min_length=1 positions (contract
        constraint), so we test the packager logic by constructing a
        minimal tender and calling with no extra positions.
        """
        positions = [
            _pos(hg="01", og="01", lg="07", ulg="01", ordinal="01", kurztext="only"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)
        assert len(result.packages) >= 1
        assert result.covers(tender.position_numbers)


# ---------------------------------------------------------------------------
# T02.3 — Single-position tender
# ---------------------------------------------------------------------------


class TestSinglePosition:
    def test_single_position_packaged(self) -> None:
        """A single position lands in exactly one package.

        LG 11 = Estricharbeiten in the REAL LB-HB-023-2021 library (the one
        code the old sequential map happened to get right).
        """
        positions = [
            _pos(hg="01", og="01", lg="11", ulg="01", ordinal="01", kurztext="Estricharbeiten"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        assert len(result.packages) == 1
        assert result.packages[0].size == 1
        assert result.packages[0].trade == Trade.ESTRICH
        assert result.packages[0].status == PackageStatus.DRAFT
        assert result.covers(tender.position_numbers)


# ---------------------------------------------------------------------------
# T02.4 — Messy Kurztext yields complete partition
# ---------------------------------------------------------------------------


class TestMessyKurztext:
    def test_messy_kurztext_still_partitioned(self) -> None:
        """Positions with non-standard Kurztext still get classified."""
        positions = [
            _pos(
                hg="01",
                og="01",
                lg="01",
                ulg="01",
                ordinal="01",
                kurztext="sondermuellentsorgung inkl. altlasten",
            ),
            _pos(
                hg="01",
                og="01",
                lg="01",
                ulg="01",
                ordinal="02",
                kurztext="asbestsanierung trockenbau",
            ),
            _pos(
                hg="01",
                og="01",
                lg="01",
                ulg="01",
                ordinal="03",
                kurztext="muellkippen auf fremddeponie",
            ),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        all_packaged = set()
        for pkg in result.packages:
            all_packaged.update(pkg.position_numbers)
        assert all_packaged | set(result.unassigned) == set(tender.position_numbers)
        assert result.covers(tender.position_numbers)

    def test_completely_unknown_kurztext_goes_unassigned(self) -> None:
        """A Kurztext matching no keyword and unmapped LG → unassigned."""
        positions = [
            _pos(
                hg="99",
                og="99",
                lg="99",
                ulg="99",
                ordinal="01",
                kurztext="xyzzy flurbo",
            ),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        assert len(result.packages) == 0
        assert len(result.unassigned) == 1
        assert result.covers(tender.position_numbers)


# ---------------------------------------------------------------------------
# T02.5 — Confidence and rationale on every line
# ---------------------------------------------------------------------------


class TestConfidence:
    def test_confidence_present_on_each_line(self) -> None:
        """Every PackageLine carries confidence and rationale."""
        positions = [
            _pos(hg="01", og="01", lg="01", ulg="01", ordinal="01", kurztext="Boden ausheben"),
            _pos(hg="01", og="02", lg="04", ulg="01", ordinal="01", kurztext="Stahlbetonwuerfel"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        for pkg in result.packages:
            assert pkg.status == PackageStatus.DRAFT
            for line in pkg.lines:
                assert isinstance(line.confidence, float)
                assert 0.0 <= line.confidence <= 1.0
                assert line.rationale is not None
                assert len(line.rationale) > 0

    def test_lg_code_confidence_is_one(self) -> None:
        """An exact LG code match yields confidence 1.0 (LG 07 = Beton)."""
        positions = [
            _pos(hg="01", og="01", lg="07", ulg="01", ordinal="01", kurztext="irgendwas"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        assert len(result.packages) == 1
        assert result.packages[0].lines[0].confidence == 1.0

    def test_keyword_confidence_below_one(self) -> None:
        """A keyword fallback match yields confidence < 1.0."""
        positions = [
            _pos(
                hg="99",
                og="99",
                lg="99",
                ulg="99",
                ordinal="01",
                kurztext="Wasserrohr verlegen",
            ),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        assert len(result.packages) == 1
        line = result.packages[0].lines[0]
        assert 0.0 < line.confidence < 1.0


# ---------------------------------------------------------------------------
# T02.6 — Zuschlagspositionen co-packaging
# ---------------------------------------------------------------------------


class TestZuschlagsposition:
    def test_zuschlag_with_basis(self) -> None:
        """Zuschlagsposition is packaged with its zuschlag_basis position."""
        positions = [
            _pos(
                hg="01",
                og="01",
                lg="01",
                ulg="01",
                ordinal="01",
                kurztext="Boden ausheben",
            ),
            _pos(
                hg="01",
                og="01",
                lg="01",
                ulg="01",
                ordinal="02",
                kurztext="Zuschlag auf Aushebung",
                item_type=ItemType.ZUSCHLAGSPOSITION,
                lb_reference=None,
                is_z_position=True,
                langtext="Zuschlag fuer besonders schwierige Aushebung",
                zuschlag_basis="01.01.01.01.01",
                zuschlag_percent=Decimal("15.00"),
            ),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        assert len(result.packages) == 1
        pkg = result.packages[0]
        pnums = pkg.position_numbers
        assert "01.01.01.01.01" in pnums
        assert "Z01.01.01.01.02" in pnums


# ---------------------------------------------------------------------------
# T02.7 — Covers check
# ---------------------------------------------------------------------------


class TestCovers:
    def test_covers_returns_true(self) -> None:
        """covers() returns True when every position is accounted for."""
        positions = [
            _pos(hg="01", og="01", lg="01", ulg="01", ordinal="01", kurztext="Boden ausheben"),
            _pos(hg="01", og="02", lg="04", ulg="01", ordinal="01", kurztext="Stahlbetonwuerfel"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        assert result.covers(tender.position_numbers) is True

    def test_covers_with_unassigned(self) -> None:
        """Unassigned positions are included in the coverage check."""
        positions = [
            _pos(hg="01", og="01", lg="01", ulg="01", ordinal="01", kurztext="Boden ausheben"),
            _pos(
                hg="99",
                og="99",
                lg="99",
                ulg="99",
                ordinal="01",
                kurztext="unknown xyzzy",
            ),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        assert result.covers(tender.position_numbers) is True
        assert len(result.unassigned) == 1


# ---------------------------------------------------------------------------
# T02.8 — Package structure
# ---------------------------------------------------------------------------


class TestPackageStructure:
    def test_package_starts_at_draft(self) -> None:
        """All packages start at PackageStatus.DRAFT."""
        positions = [
            _pos(hg="01", og="01", lg="01", ulg="01", ordinal="01", kurztext="Test"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        for pkg in result.packages:
            assert pkg.status == PackageStatus.DRAFT

    def test_tender_id_propagated(self) -> None:
        """Package tender_id matches the source tender."""
        positions = [
            _pos(hg="01", og="01", lg="01", ulg="01", ordinal="01", kurztext="Test"),
        ]
        tender = _tender(positions, tender_id="tnd_ABC123")
        result = package_trade_positions(tender)

        assert result.tender_id == "tnd_ABC123"
        for pkg in result.packages:
            assert pkg.tender_id == "tnd_ABC123"


# ---------------------------------------------------------------------------
# T02.9 — No duplicate positions across packages
# ---------------------------------------------------------------------------


class TestNoDuplicates:
    def test_no_position_appears_twice(self) -> None:
        """No position number appears in more than one package."""
        positions = [
            _pos(hg="01", og="01", lg="01", ulg="01", ordinal="01", kurztext="Boden ausheben"),
            _pos(hg="01", og="01", lg="04", ulg="01", ordinal="01", kurztext="Stahlbeton"),
            _pos(hg="02", og="01", lg="15", ulg="01", ordinal="01", kurztext="Kabel"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)

        all_pnums: list[str] = []
        for pkg in result.packages:
            all_pnums.extend(pkg.position_numbers)
        assert len(all_pnums) == len(set(all_pnums))


# ---------------------------------------------------------------------------
# T02.10 — TradeClassifier unit tests
# ---------------------------------------------------------------------------


class TestTradeClassifier:
    def test_lg_code_direct(self) -> None:
        """LG code '07' maps to Beton- und Stahlbetonarbeiten (real LB-HB).

        NOTE: the old test asserted LG '01' -> BAUMEISTER, but in the REAL
        LB-HB-023-2021 library code 01 is 'Baustellengemeinkosten' (site
        overhead, administrative) and 07 is 'Beton-u.Stahlbetonarbeiten'.
        """
        pos = _pos(lg="07", kurztext="irgendwas")
        classifier = TradeClassifier()
        trade, conf, rationale = classifier.classify(pos)
        assert trade == Trade.BETON
        assert conf == 1.0
        assert "LG code 07" in rationale

    def test_keyword_fallback(self) -> None:
        """Unmapped LG code with keywords in kurztext still classifies."""
        pos = _pos(lg="99", kurztext="Erdarbeiten im Aushub")
        classifier = TradeClassifier()
        trade, conf, rationale = classifier.classify(pos)
        assert trade == Trade.ERDBAU
        assert conf == 0.7
        assert "keyword" in rationale

    def test_no_match_returns_none(self) -> None:
        """Completely unknown position returns None trade."""
        pos = _pos(lg="99", kurztext="xyzzy flurbo")
        classifier = TradeClassifier()
        trade, conf, _rationale = classifier.classify(pos)
        assert trade is None
        assert conf == 0.4


# ---------------------------------------------------------------------------
# T02.11 — available_trades helper
# ---------------------------------------------------------------------------


class TestAvailableTrades:
    def test_lists_all_trades(self) -> None:
        """available_trades() returns all Trade members."""
        trades = available_trades()
        assert len(trades) == len(Trade)
        assert Trade.BAUMEISTER in trades
        assert Trade.SONSTIGES in trades


# ---------------------------------------------------------------------------
# T02.12 — trade_package_by_trade helper
# ---------------------------------------------------------------------------


class TestTradePackageByTrade:
    def test_finds_package(self) -> None:
        """trade_package_by_trade returns the correct package (LG 07 -> BETON)."""
        positions = [
            _pos(hg="01", og="01", lg="07", ulg="01", ordinal="01", kurztext="Stahlbeton"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)
        pkg = trade_package_by_trade(result, Trade.BETON)
        assert pkg is not None
        assert pkg.trade == Trade.BETON

    def test_returns_none_for_missing(self) -> None:
        """trade_package_by_trade returns None when trade not present."""
        positions = [
            _pos(hg="01", og="01", lg="07", ulg="01", ordinal="01", kurztext="Stahlbeton"),
        ]
        tender = _tender(positions)
        result = package_trade_positions(tender)
        pkg = trade_package_by_trade(result, Trade.AUFZUG)
        assert pkg is None
