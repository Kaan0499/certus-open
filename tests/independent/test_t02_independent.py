"""INDEPENDENT contract tests for the T02 packaging contract.

Written as the team's independence check. These tests
are derived from the FROZEN contract ``spec/contracts/packaging.py`` and the
T02 acceptance criteria in ``tasks/dag.yaml`` - NOT from any implementer's
code. They must pass against any correct implementation of T02, or fail
against a broken one, without ever importing a domain module.

The partition invariant is checked in two independent ways:

1. **Contract enforcement** - ``TradePackageSet`` itself rejects an overlap,
   a position that is both packaged and unassigned, and a package from
   another tender.
2. **Independent property** - ``assert_valid_partition`` re-derives the
   invariant from a ``StructuredTender`` (no overlap, no omission, no
   invention) and checks any built ``TradePackageSet`` against it, so the
   tests do not merely trust the contract's own validators.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from spec.contracts.packaging import (
    PackageLine,
    PackageStatus,
    Trade,
    TradePackage,
    TradePackageSet,
)
from spec.contracts.tender import ItemType, Position, StructuredTender

TENDER_ID = "tnd_independent_t02"


def make_position(ordinal: str = "01", **overrides) -> Position:
    data = {
        "hauptgruppe": "01",
        "obergruppe": "01",
        "leistungsgruppe": "01",
        "unterleistungsgruppe": "01",
        "ordinal": ordinal,
        "kurztext": "Beton C25/30 liefern und einbauen",
        "quantity": "1.000",
        "unit": "m3",
    }
    data.update(overrides)
    return Position(**data)


def make_tender(*positions: Position) -> StructuredTender:
    return StructuredTender(
        title="Unabhaengiges Test-Bauvorhaben",
        source_document_id="doc-independent-t02",
        positions=list(positions),
    )


def make_package(
    *position_numbers: str,
    package_id: str | None = None,
    trade: Trade = Trade.BETON,
    name: str = "Betonarbeiten",
    **overrides,
) -> TradePackage:
    tender_id = overrides.pop("tender_id", TENDER_ID)
    return TradePackage(
        package_id=package_id or "pkg_independent",
        tender_id=tender_id,
        trade=trade,
        name=name,
        lines=[PackageLine(position_number=n) for n in position_numbers],
        **overrides,
    )


def assert_valid_partition(tender: StructuredTender, tps: TradePackageSet) -> None:
    """Re-derive the partition invariant from the tender and check the set.

    No overlap, no omission, no invention, nothing both packaged and
    unassigned, and no cross-tender package.
    """
    numbers = set(tender.position_numbers)
    owner: dict[str, str] = {}
    packaged: set[str] = set()

    for pkg in tps.packages:
        assert pkg.tender_id == tps.tender_id, (
            f"package {pkg.package_id} belongs to {pkg.tender_id!r}, not {tps.tender_id!r}"
        )
        for number in pkg.position_numbers:
            assert number not in owner, f"{number} is in two packages"
            owner[number] = pkg.package_id
            packaged.add(number)

    # no invention: every packaged position exists in the tender
    assert packaged <= numbers
    # no invention on the unassigned list either
    assert set(tps.unassigned) <= numbers
    # a position cannot be both packaged and unassigned
    assert not (packaged & set(tps.unassigned))
    # no omission: every tender position is packaged or explicitly unassigned
    assert numbers <= (packaged | set(tps.unassigned))


# --------------------------------------------------------------------------
# The partition invariant - independent property
# --------------------------------------------------------------------------


def test_partition_exactly_one_place_no_overlap_no_omission():
    tender = make_tender(
        make_position(ordinal="01"),
        make_position(ordinal="02"),
        make_position(ordinal="03"),
    )
    numbers = tender.position_numbers
    tps = TradePackageSet(
        tender_id=TENDER_ID,
        packages=[
            make_package(numbers[0], numbers[1], package_id="pkg_beton"),
        ],
        unassigned=[numbers[2]],
    )

    assert_valid_partition(tender, tps)
    assert tps.covers(numbers) is True
    assert tps.covered_positions == {numbers[0], numbers[1]}
    assert tps.unassigned == [numbers[2]]


def test_partition_all_packaged_nothing_unassigned():
    tender = make_tender(
        make_position(ordinal="01"),
        make_position(ordinal="02"),
    )
    numbers = tender.position_numbers
    tps = TradePackageSet(
        tender_id=TENDER_ID,
        packages=[make_package(numbers[0], numbers[1])],
        unassigned=[],
    )

    assert_valid_partition(tender, tps)
    assert tps.covers(numbers) is True
    assert tps.unassigned == []


def test_partition_nothing_packaged_all_unassigned():
    tender = make_tender(make_position(ordinal="01"), make_position(ordinal="02"))
    numbers = tender.position_numbers
    tps = TradePackageSet(tender_id=TENDER_ID, packages=[], unassigned=numbers)

    assert_valid_partition(tender, tps)
    assert tps.covers(numbers) is True
    assert tps.packages == []
    assert tps.covered_positions == set()


def test_covers_false_when_a_position_is_nowhere():
    # A TradePackageSet does not know the tender; the packager is responsible
    # for passing every position either packaged or unassigned. A set that
    # forgets a position must be detectable by the caller via covers().
    tender = make_tender(
        make_position(ordinal="01"),
        make_position(ordinal="02"),
    )
    numbers = tender.position_numbers
    tps = TradePackageSet(
        tender_id=TENDER_ID,
        packages=[make_package(numbers[0])],
        unassigned=[],  # numbers[1] is omitted
    )

    assert tps.covers(numbers) is False
    assert tps.covers([numbers[0]]) is True


def test_covers_requires_passing_the_full_position_list():
    tps = TradePackageSet(tender_id=TENDER_ID, packages=[], unassigned=[])
    assert tps.covers([]) is True
    # covers() is a subset check against the caller-supplied list: a number
    # that is nowhere in the set fails even if the list only has that number.
    assert tps.covers(["01.01.01.01.99"]) is False


# --------------------------------------------------------------------------
# The partition invariant - contract enforcement
# --------------------------------------------------------------------------


def test_contract_rejects_a_position_in_two_packages():
    number = "01.01.01.01.01"
    with pytest.raises(ValidationError):
        TradePackageSet(
            tender_id=TENDER_ID,
            packages=[
                make_package(number, package_id="pkg_a"),
                make_package(number, package_id="pkg_b"),
            ],
        )


def test_contract_rejects_a_position_both_packaged_and_unassigned():
    number = "01.01.01.01.01"
    with pytest.raises(ValidationError):
        TradePackageSet(
            tender_id=TENDER_ID,
            packages=[make_package(number)],
            unassigned=[number],
        )


def test_contract_rejects_a_package_from_another_tender():
    number = "01.01.01.01.01"
    with pytest.raises(ValidationError):
        TradePackageSet(
            tender_id=TENDER_ID,
            packages=[make_package(number, tender_id="tnd_other_tender")],
        )


def test_partition_survives_mutation():
    # CertusModel sets validate_assignment=True: the partition invariant must
    # also hold after field reassignment, not just at construction.
    number = "01.01.01.01.01"
    tps = TradePackageSet(tender_id=TENDER_ID, packages=[], unassigned=[])
    with pytest.raises(ValidationError):
        tps.unassigned = [number]
        tps.packages = [make_package(number)]
    # and the reverse order
    tps2 = TradePackageSet(tender_id=TENDER_ID, packages=[make_package(number)])
    with pytest.raises(ValidationError):
        tps2.unassigned = [number]


# --------------------------------------------------------------------------
# TradePackage and PackageLine invariants
# --------------------------------------------------------------------------


def test_a_package_cannot_contain_the_same_position_twice():
    number = "01.01.01.01.01"
    with pytest.raises(ValidationError):
        TradePackage(
            tender_id=TENDER_ID,
            trade=Trade.BETON,
            name="Beton",
            lines=[
                PackageLine(position_number=number),
                PackageLine(position_number=number),
            ],
        )


def test_a_package_cannot_be_empty():
    with pytest.raises(ValidationError):
        TradePackage(
            tender_id=TENDER_ID,
            trade=Trade.BETON,
            name="Beton",
            lines=[],
        )


def test_a_package_line_needs_a_position_number():
    with pytest.raises(ValidationError):
        PackageLine(position_number="")
    PackageLine(position_number="01.01.01.01.01")


def test_packages_start_as_draft():
    pkg = make_package("01.01.01.01.01")
    assert pkg.status is PackageStatus.DRAFT


def test_package_exposes_its_position_numbers_and_size():
    pkg = make_package("01.01.01.01.01", "01.01.01.01.02")
    assert pkg.position_numbers == ["01.01.01.01.01", "01.01.01.01.02"]
    assert pkg.size == 2


# --------------------------------------------------------------------------
# Confidence on every package line
# --------------------------------------------------------------------------


def test_every_line_carries_a_confidence_in_unit_interval():
    numbers = ["01.01.01.01.01", "01.01.01.01.02", "01.01.01.01.03"]
    tps = TradePackageSet(
        tender_id=TENDER_ID,
        packages=[make_package(*numbers)],
        unassigned=[],
    )
    for pkg in tps.packages:
        for line in pkg.lines:
            assert isinstance(line.confidence, float)
            assert 0.0 <= line.confidence <= 1.0


def test_confidence_bounds_are_enforced():
    PackageLine(position_number="01.01.01.01.01", confidence=0.0)
    PackageLine(position_number="01.01.01.01.01", confidence=1.0)
    with pytest.raises(ValidationError):
        PackageLine(position_number="01.01.01.01.01", confidence=1.5)
    with pytest.raises(ValidationError):
        PackageLine(position_number="01.01.01.01.01", confidence=-0.01)


def test_rationale_is_optional_and_capped():
    line = PackageLine(position_number="01.01.01.01.01")
    assert line.rationale is None
    PackageLine(position_number="01.01.01.01.01", rationale="r" * 1000)
    with pytest.raises(ValidationError):
        PackageLine(position_number="01.01.01.01.01", rationale="r" * 1001)


# --------------------------------------------------------------------------
# Empty / single-position tenders
# --------------------------------------------------------------------------


def test_single_position_tender_partitions_into_one_package():
    tender = make_tender(make_position(ordinal="01"))
    numbers = tender.position_numbers
    tps = TradePackageSet(
        tender_id=TENDER_ID,
        packages=[make_package(numbers[0])],
        unassigned=[],
    )

    assert_valid_partition(tender, tps)
    assert tps.covers(numbers) is True
    assert len(tps.packages) == 1
    assert tps.packages[0].size == 1
    assert tps.covered_positions == set(numbers)


def test_single_position_tender_unassigned_when_no_trade_matches():
    # The contract must allow the packager to leave the single position
    # unassigned rather than force-fit it into a package.
    tender = make_tender(make_position(ordinal="01"))
    numbers = tender.position_numbers
    tps = TradePackageSet(tender_id=TENDER_ID, packages=[], unassigned=numbers)

    assert_valid_partition(tender, tps)
    assert tps.covers(numbers) is True
    assert tps.packages == []
    assert tps.unassigned == numbers


def test_empty_packaging_extreme_is_expressible():
    # StructuredTender requires at least one position (contract), so the
    # 'empty' extreme here is: a tender whose positions all went unassigned
    # (zero packages produced). covers() must be True and invariant holds.
    tender = make_tender(
        make_position(ordinal="01"),
        make_position(ordinal="02"),
        make_position(ordinal="03"),
    )
    numbers = tender.position_numbers
    tps = TradePackageSet(tender_id=TENDER_ID, packages=[], unassigned=numbers)

    assert_valid_partition(tender, tps)
    assert tps.covers(numbers) is True
    assert tps.covered_positions == set()


# --------------------------------------------------------------------------
# Acceptance criterion: Zuschlagspositionen travel with their basis
# --------------------------------------------------------------------------

# The co-packaging of a Zuschlagsposition with the position named in
# zuschlag_basis is T02 packager behaviour, not a contract field. The
# contract must at least NOT block the required outcome: a package holding
# both the surcharge and its basis must validate.


def test_contract_permits_zuschlag_and_basis_in_the_same_package():
    basis = "01.01.01.01.01"
    tender = make_tender(
        make_position(ordinal="01"),
        make_position(
            ordinal="02",
            item_type=ItemType.ZUSCHLAGSPOSITION,
            zuschlag_basis=basis,
            kurztext="Zuschlag auf Position 01",
        ),
    )
    numbers = tender.position_numbers
    tps = TradePackageSet(
        tender_id=TENDER_ID,
        packages=[make_package(*numbers)],
        unassigned=[],
    )

    assert_valid_partition(tender, tps)
    assert tps.covers(numbers) is True


# --------------------------------------------------------------------------
# Cross-cutting: a valid partition for a realistic multi-trade tender
# --------------------------------------------------------------------------


def test_multi_trade_tender_partition_holds_arithmetic():
    tender = make_tender(
        make_position(ordinal="01", leistungsgruppe="01"),  # Erdarbeiten
        make_position(ordinal="02", leistungsgruppe="02"),  # Beton
        make_position(ordinal="03", leistungsgruppe="99"),  # no trade match
    )
    numbers = tender.position_numbers
    tps = TradePackageSet(
        tender_id=TENDER_ID,
        packages=[
            make_package(
                numbers[0],
                trade=Trade.ERDBAU,
                name="Erdarbeiten",
                package_id="pkg_erd",
            ),
            make_package(
                numbers[1],
                trade=Trade.BETON,
                name="Betonarbeiten",
                package_id="pkg_beton",
            ),
        ],
        unassigned=[numbers[2]],
    )

    assert_valid_partition(tender, tps)
    assert tps.covers(numbers) is True
    assert len(tps.packages) == 2
    assert sum(pkg.size for pkg in tps.packages) + len(tps.unassigned) == len(numbers)
