"""T03 tests: supplier CRUD, ranking, price request creation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from domains.construction.supplier_match import (
    DuplicateSupplierError,
    PriceRequestError,
    SupplierHistory,
    SupplierNotFoundError,
    SupplierRepository,
    create_price_request,
    is_token_expired,
    rank_suppliers_for_package,
    rank_suppliers_for_package_set,
)
from spec.contracts.packaging import (
    PackageLine,
    Trade,
    TradePackage,
    TradePackageSet,
)
from spec.contracts.supplier import Supplier

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _make_supplier(
    *,
    supplier_id: str = "sup_abc123",
    name: str = "Test GmbH",
    email: str | None = "info@test.example.com",
    trades: list[Trade] | None = None,
    active: bool = True,
) -> Supplier:
    return Supplier(
        supplier_id=supplier_id,
        name=name,
        email=email,
        trades=trades or [Trade.ELEKTRO],
        active=active,
    )


def _make_package(
    *,
    package_id: str = "pkg_001",
    tender_id: str = "tnd_001",
    trade: Trade = Trade.ELEKTRO,
) -> TradePackage:
    return TradePackage(
        package_id=package_id,
        tender_id=tender_id,
        trade=trade,
        name="Elektro",
        lines=[PackageLine(position_number="01.001")],
    )


def _make_package_set(
    *,
    tender_id: str = "tnd_001",
    trades: list[Trade] | None = None,
) -> TradePackageSet:
    trades = trades or [Trade.ELEKTRO, Trade.SANITAER]
    packages = []
    for i, trade in enumerate(trades, 1):
        packages.append(
            TradePackage(
                package_id=f"pkg_{i:03d}",
                tender_id=tender_id,
                trade=trade,
                name=trade.value,
                lines=[PackageLine(position_number=f"0{i}.001")],
            )
        )
    return TradePackageSet(tender_id=tender_id, packages=packages)


# --------------------------------------------------------------------------
# CRUD tests
# --------------------------------------------------------------------------


class TestSupplierCRUD:
    """Basic CRUD operations on the repository."""

    def test_create_and_get(self) -> None:
        repo = SupplierRepository()
        s = _make_supplier()
        repo.create(s)
        assert repo.get(s.supplier_id) == s

    def test_get_missing_raises(self) -> None:
        repo = SupplierRepository()
        with pytest.raises(SupplierNotFoundError):
            repo.get("sup_nonexistent")

    def test_create_duplicate_raises(self) -> None:
        repo = SupplierRepository()
        s = _make_supplier()
        repo.create(s)
        with pytest.raises(DuplicateSupplierError):
            repo.create(s)

    def test_update_existing(self) -> None:
        repo = SupplierRepository()
        s = _make_supplier()
        repo.create(s)
        updated = s.model_copy(update={"name": "Updated GmbH"})
        repo.update(updated)
        assert repo.get(s.supplier_id).name == "Updated GmbH"

    def test_update_missing_raises(self) -> None:
        repo = SupplierRepository()
        s = _make_supplier()
        with pytest.raises(SupplierNotFoundError):
            repo.update(s)

    def test_delete_existing(self) -> None:
        repo = SupplierRepository()
        s = _make_supplier()
        repo.create(s)
        repo.delete(s.supplier_id)
        with pytest.raises(SupplierNotFoundError):
            repo.get(s.supplier_id)

    def test_delete_missing_raises(self) -> None:
        repo = SupplierRepository()
        with pytest.raises(SupplierNotFoundError):
            repo.delete("sup_nonexistent")

    def test_list_all(self) -> None:
        repo = SupplierRepository()
        s1 = _make_supplier(supplier_id="sup_1", name="One")
        s2 = _make_supplier(supplier_id="sup_2", name="Two")
        repo.create(s1)
        repo.create(s2)
        assert len(repo.list_all()) == 2

    def test_list_active_filters_inactive(self) -> None:
        repo = SupplierRepository()
        s1 = _make_supplier(supplier_id="sup_1", active=True)
        s2 = _make_supplier(supplier_id="sup_2", active=False)
        repo.create(s1)
        repo.create(s2)
        active = repo.list_active()
        assert len(active) == 1
        assert active[0].supplier_id == "sup_1"

    def test_list_contactable_requires_email(self) -> None:
        repo = SupplierRepository()
        s1 = _make_supplier(supplier_id="sup_1", email="a@b.example.com")
        s2 = _make_supplier(supplier_id="sup_2", email=None)
        repo.create(s1)
        repo.create(s2)
        contactable = repo.list_contactable()
        assert len(contactable) == 1
        assert contactable[0].supplier_id == "sup_1"

    def test_find_by_trade(self) -> None:
        repo = SupplierRepository()
        s1 = _make_supplier(supplier_id="sup_1", trades=[Trade.ELEKTRO, Trade.SANITAER])
        s2 = _make_supplier(supplier_id="sup_2", trades=[Trade.MALER])
        repo.create(s1)
        repo.create(s2)
        found = repo.find_by_trade(Trade.SANITAER.value)
        assert len(found) == 1
        assert found[0].supplier_id == "sup_1"

    def test_count(self) -> None:
        repo = SupplierRepository()
        assert repo.count() == 0
        repo.create(_make_supplier(supplier_id="sup_1"))
        assert repo.count() == 1


# --------------------------------------------------------------------------
# ATU UID validation
# --------------------------------------------------------------------------


class TestATUValidation:
    """Malformed ATU UID numbers are rejected."""

    def test_valid_atu_accepted(self) -> None:
        s = Supplier(
            name="Valid",
            email="a@b.example.com",
            uid_number="ATU12345678",
        )
        assert s.uid_number == "ATU12345678"

    def test_atu_case_normalised(self) -> None:
        s = Supplier(
            name="Case",
            email="a@b.example.com",
            uid_number="atu12345678",
        )
        assert s.uid_number == "ATU12345678"

    def test_atu_with_spaces_normalised(self) -> None:
        s = Supplier(
            name="Spaces",
            email="a@b.example.com",
            uid_number="ATU 123 456 78",
        )
        assert s.uid_number == "ATU12345678"

    def test_invalid_atu_rejected(self) -> None:
        with pytest.raises(ValidationError):
            Supplier(name="Bad", email="a@b.example.com", uid_number="INVALID")

    def test_atu_wrong_length_rejected(self) -> None:
        with pytest.raises(ValidationError):
            Supplier(name="Bad", email="a@b.example.com", uid_number="ATU12345")


# --------------------------------------------------------------------------
# is_contactable
# --------------------------------------------------------------------------


class TestIsContactable:
    """Suppliers with no email report is_contactable False."""

    def test_contactable_with_email(self) -> None:
        s = _make_supplier(email="info@test.example.com")
        assert s.is_contactable is True

    def test_not_contactable_no_email(self) -> None:
        s = _make_supplier(email=None)
        assert s.is_contactable is False

    def test_not_contactable_inactive(self) -> None:
        s = _make_supplier(email="info@test.example.com", active=False)
        assert s.is_contactable is False


# --------------------------------------------------------------------------
# Ranking tests
# --------------------------------------------------------------------------


class TestRanking:
    """Ranking logic: trade coverage, history, determinism."""

    def test_trade_coverage_filtering(self) -> None:
        """Only suppliers with the required trade rank highest."""
        pkg = _make_package(trade=Trade.ELEKTRO)
        s_elec = _make_supplier(
            supplier_id="sup_elec",
            name="Elektro GmbH",
            trades=[Trade.ELEKTRO],
        )
        s_maler = _make_supplier(
            supplier_id="sup_maler",
            name="Maler GmbH",
            trades=[Trade.MALER],
        )
        matches = rank_suppliers_for_package(pkg, [s_elec, s_maler])
        assert len(matches) == 2
        # Elektro supplier should rank first (trade coverage = 1.0)
        assert matches[0].supplier_id == "sup_elec"
        assert matches[0].score == 1.0
        assert any("covers trade" in r for r in matches[0].reasons)
        # Maler supplier should rank second (trade coverage = 0.0)
        assert matches[1].supplier_id == "sup_maler"
        assert matches[1].score == 0.0
        assert any("does not cover" in r for r in matches[1].reasons)

    def test_ranking_with_full_history(self) -> None:
        """When history is provided, it affects ranking order."""
        pkg = _make_package(trade=Trade.ELEKTRO)
        s1 = _make_supplier(supplier_id="sup_1", name="One")
        s2 = _make_supplier(supplier_id="sup_2", name="Two")
        history = {
            "sup_1": SupplierHistory(
                past_responsiveness=0.9,
                past_price_competitiveness=0.8,
            ),
            "sup_2": SupplierHistory(
                past_responsiveness=0.5,
                past_price_competitiveness=0.6,
            ),
        }
        matches = rank_suppliers_for_package(pkg, [s1, s2], history)
        assert len(matches) == 2
        # Both cover the trade, but sup_1 has better history
        assert matches[0].supplier_id == "sup_1"
        assert matches[1].supplier_id == "sup_2"

    def test_ranking_with_missing_history(self) -> None:
        """When some suppliers have history and others don't, those with data rank first."""
        pkg = _make_package(trade=Trade.ELEKTRO)
        s1 = _make_supplier(supplier_id="sup_1", name="One")
        s2 = _make_supplier(supplier_id="sup_2", name="Two")
        history = {
            "sup_1": SupplierHistory(
                past_responsiveness=0.9,
                past_price_competitiveness=0.8,
            ),
            # sup_2 has no history
        }
        matches = rank_suppliers_for_package(pkg, [s1, s2], history)
        assert len(matches) == 2
        # sup_1 has history data, should rank first
        assert matches[0].supplier_id == "sup_1"

    def test_ranking_all_none_history(self) -> None:
        """When all history is None, ranking is based on supplier_id (deterministic)."""
        pkg = _make_package(trade=Trade.ELEKTRO)
        s1 = _make_supplier(supplier_id="sup_1", name="One")
        s2 = _make_supplier(supplier_id="sup_2", name="Two")
        matches = rank_suppliers_for_package(pkg, [s1, s2])
        assert len(matches) == 2
        # Both cover the trade, no history, sorted by supplier_id
        assert matches[0].supplier_id == "sup_1"
        assert matches[1].supplier_id == "sup_2"

    def test_ranking_score_in_range(self) -> None:
        """SupplierMatch.score is always in [0,1]."""
        pkg = _make_package(trade=Trade.ELEKTRO)
        s = _make_supplier()
        matches = rank_suppliers_for_package(pkg, [s])
        assert len(matches) == 1
        assert 0.0 <= matches[0].score <= 1.0

    def test_ranking_has_reasons(self) -> None:
        """Every match carries at least one reason."""
        pkg = _make_package(trade=Trade.ELEKTRO)
        s = _make_supplier()
        matches = rank_suppliers_for_package(pkg, [s])
        assert len(matches) == 1
        assert len(matches[0].reasons) >= 1

    def test_ranking_deterministic(self) -> None:
        """Same inputs always produce the same output."""
        pkg = _make_package(trade=Trade.ELEKTRO)
        suppliers = [_make_supplier(supplier_id=f"sup_{i}", name=f"Sup {i}") for i in range(10)]
        history = {
            f"sup_{i}": SupplierHistory(
                past_responsiveness=i / 10.0,
                past_price_competitiveness=(10 - i) / 10.0,
            )
            for i in range(10)
        }
        result1 = rank_suppliers_for_package(pkg, suppliers, history)
        result2 = rank_suppliers_for_package(pkg, suppliers, history)
        assert [m.supplier_id for m in result1] == [m.supplier_id for m in result2]

    def test_inactive_suppliers_excluded(self) -> None:
        """Inactive suppliers are never returned as candidates."""
        pkg = _make_package(trade=Trade.ELEKTRO)
        s_active = _make_supplier(supplier_id="sup_active", active=True)
        s_inactive = _make_supplier(supplier_id="sup_inactive", active=False)
        matches = rank_suppliers_for_package(pkg, [s_active, s_inactive])
        assert len(matches) == 1
        assert matches[0].supplier_id == "sup_active"

    def test_no_email_suppliers_excluded(self) -> None:
        """Suppliers with no email are never returned as candidates."""
        pkg = _make_package(trade=Trade.ELEKTRO)
        s_contactable = _make_supplier(supplier_id="sup_ok", email="a@b.example.com")
        s_no_email = _make_supplier(supplier_id="sup_noemail", email=None)
        matches = rank_suppliers_for_package(pkg, [s_contactable, s_no_email])
        assert len(matches) == 1
        assert matches[0].supplier_id == "sup_ok"

    def test_rank_suppliers_for_package_set(self) -> None:
        """Ranking a package set returns one match list per package."""
        ps = _make_package_set(trades=[Trade.ELEKTRO, Trade.SANITAER])
        s_elec = _make_supplier(
            supplier_id="sup_elec",
            name="Elektro",
            trades=[Trade.ELEKTRO],
        )
        s_san = _make_supplier(
            supplier_id="sup_san",
            name="Sanitär",
            trades=[Trade.SANITAER],
        )
        s_both = _make_supplier(
            supplier_id="sup_both",
            name="Both",
            trades=[Trade.ELEKTRO, Trade.SANITAER],
        )
        results = rank_suppliers_for_package_set(ps, [s_elec, s_san, s_both])
        assert len(results) == 2
        # First package (ELEKTRO): sup_both and sup_elec cover the trade
        elec_match_ids = [m.supplier_id for m in results[0]]
        assert "sup_both" in elec_match_ids
        assert "sup_elec" in elec_match_ids
        # Second package (SANITAER): sup_both and sup_san cover the trade
        san_match_ids = [m.supplier_id for m in results[1]]
        assert "sup_both" in san_match_ids
        assert "sup_san" in san_match_ids


# --------------------------------------------------------------------------
# PriceRequest tests
# --------------------------------------------------------------------------


class TestPriceRequest:
    """PriceRequest creation, token uniqueness, and expiry."""

    def test_create_price_request(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        req = create_price_request(
            tender_id="tnd_001",
            package=pkg,
            supplier=supplier,
        )
        assert req.tender_id == "tnd_001"
        assert req.package_id == pkg.package_id
        assert req.supplier_id == supplier.supplier_id
        assert len(req.token) >= 32
        assert req.status.value == "draft"
        assert req.due_at is not None

    def test_token_unique_per_request(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        tokens = set()
        for _i in range(50):
            req = create_price_request(
                tender_id="tnd_001",
                package=pkg,
                supplier=supplier,
            )
            tokens.add(req.token)
        assert len(tokens) == 50

    def test_token_min_length(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        req = create_price_request(
            tender_id="tnd_001",
            package=pkg,
            supplier=supplier,
        )
        assert len(req.token) >= 32

    def test_non_contactable_supplier_raises(self) -> None:
        supplier = _make_supplier(email=None)
        pkg = _make_package()
        with pytest.raises(PriceRequestError, match="not contactable"):
            create_price_request(
                tender_id="tnd_001",
                package=pkg,
                supplier=supplier,
            )

    def test_inactive_supplier_raises(self) -> None:
        supplier = _make_supplier(active=False)
        pkg = _make_package()
        with pytest.raises(PriceRequestError, match="not contactable"):
            create_price_request(
                tender_id="tnd_001",
                package=pkg,
                supplier=supplier,
            )

    def test_disclosed_positions_subset_validation(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        with pytest.raises(PriceRequestError, match="not in package"):
            create_price_request(
                tender_id="tnd_001",
                package=pkg,
                supplier=supplier,
                disclosed_positions=["99.999"],
            )

    def test_disclosed_positions_valid(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        req = create_price_request(
            tender_id="tnd_001",
            package=pkg,
            supplier=supplier,
            disclosed_positions=["01.001"],
        )
        assert req.disclosed_positions == ["01.001"]

    def test_custom_ttl(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        now = datetime.now(UTC)
        req = create_price_request(
            tender_id="tnd_001",
            package=pkg,
            supplier=supplier,
            ttl_days=7,
        )
        assert req.due_at is not None
        diff = req.due_at - now
        assert 6 <= diff.days <= 7

    def test_custom_due_at(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        # relative to now: the contract only requires due_at > created_at, so
        # pinning a calendar date turns this test into a time bomb.
        deadline = datetime.now(tz=UTC) + timedelta(days=7)
        req = create_price_request(
            tender_id="tnd_001",
            package=pkg,
            supplier=supplier,
            due_at=deadline,
        )
        assert req.due_at == deadline


# --------------------------------------------------------------------------
# Token expiry tests
# --------------------------------------------------------------------------


class TestTokenExpiry:
    """Token expiry behaviour."""

    def test_not_expired_when_no_due_at(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        req = create_price_request(
            tender_id="tnd_001",
            package=pkg,
            supplier=supplier,
        )
        # Override due_at to None (bypassing validator by creating fresh)
        req_no_due = req.model_copy(update={"due_at": None})
        assert is_token_expired(req_no_due) is False

    def test_not_expired_before_due(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        req = create_price_request(
            tender_id="tnd_001",
            package=pkg,
            supplier=supplier,
            ttl_days=30,
        )
        # Check immediately — should not be expired
        assert is_token_expired(req, now=req.created_at) is False

    def test_expired_after_due(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        req = create_price_request(
            tender_id="tnd_001",
            package=pkg,
            supplier=supplier,
            ttl_days=30,
        )
        # Check well past the due date
        future = req.created_at + timedelta(days=60)
        assert is_token_expired(req, now=future) is True

    def test_expired_at_boundary(self) -> None:
        supplier = _make_supplier()
        pkg = _make_package()
        req = create_price_request(
            tender_id="tnd_001",
            package=pkg,
            supplier=supplier,
        )
        # Exactly at due_at — not expired (strictly greater)
        assert is_token_expired(req, now=req.due_at) is False
        # One second after — expired
        assert is_token_expired(req, now=req.due_at + timedelta(seconds=1)) is True
