"""T04 regression: large packages must dispatch despite the 8000-char cap.

``render_price_request_email`` used to list every disclosed position; the
frozen ``PriceRequest.body_preview`` contract (spec/contracts/supplier.py)
allows at most 8000 characters, so any package with enough positions failed
at dispatch with a ValidationError.  The renderer now summarizes the
position list once the joined list would exceed ``POSITIONS_LIST_MAX_CHARS``,
keeping the rendered body (and thus ``body_preview``) far below the cap.
"""

from __future__ import annotations

from datetime import timedelta

from domains.construction.outreach import (
    build_price_requests_for_package,
    render_price_request_email,
)
from domains.construction.outreach.dispatcher import (
    POSITIONS_LIST_MAX_CHARS,
    POSITIONS_LIST_SHOWN,
)
from domains.construction.supplier_match import create_price_request
from spec.contracts.base import utc_now
from spec.contracts.packaging import PackageLine, Trade, TradePackage
from spec.contracts.supplier import RequestStatus, Supplier, SupplierMatch

BODY_PREVIEW_MAX_CHARS = 8000

SUPPLIER_ID = "sup_1"
PACKAGE_ID = "pkg_1"
TENDER_ID = "tnd_1"
TENDER_TITLE = "Bauvorhaben Linz"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _pos(i: int) -> str:
    """A realistic LV position number, unique for the ranges used here."""
    return f"{i // 100 + 1:02d}.{i % 100 + 1:03d}"


def _pos_long(i: int) -> str:
    """A realistic long LV position number, unique for i <= 5000."""
    return f"01.01.01.{i:05d}"


def _supplier() -> Supplier:
    return Supplier(
        supplier_id=SUPPLIER_ID,
        name="Acme GmbH",
        email="a@b.example.com",
        contact_person="Max Mustermann",
        trades=[Trade.ELEKTRO],
    )


def _package(position_count: int, long: bool = False) -> TradePackage:
    gen = _pos_long if long else _pos
    positions = [gen(i) for i in range(1, position_count + 1)]
    return TradePackage(
        package_id=PACKAGE_ID,
        tender_id=TENDER_ID,
        trade=Trade.ELEKTRO,
        name="Elektroinstallation",
        lines=[PackageLine(position_number=p) for p in positions],
    )


def _render(position_count: int, long: bool = False):
    package = _package(position_count, long=long)
    supplier = _supplier()
    request = create_price_request(
        tender_id=TENDER_ID,
        package=package,
        supplier=supplier,
        disclosed_positions=package.position_numbers,
    )
    return render_price_request_email(
        supplier, package, request, tender_title=TENDER_TITLE
    ), request


# ---------------------------------------------------------------------------
# 1. Large package (5,000 positions) must dispatch
# ---------------------------------------------------------------------------


class TestLargePackageDispatch:
    def test_5000_positions_body_under_8000_chars(self) -> None:
        (_subject, body), _ = _render(5000, long=True)
        assert len(body) < BODY_PREVIEW_MAX_CHARS

    def test_5000_positions_body_preview_set_succeeds(self) -> None:
        """End-to-end: build_price_requests_for_package must not raise."""
        package = _package(5000, long=True)
        supplier = _supplier()
        match = SupplierMatch(package_id=PACKAGE_ID, supplier_id=SUPPLIER_ID, score=0.8)
        requests = build_price_requests_for_package(
            package=package,
            matches=[match],
            suppliers=[supplier],
            tender_id=TENDER_ID,
            tender_title=TENDER_TITLE,
            disclosed_positions=package.position_numbers,
        )
        assert len(requests) == 1
        request = requests[0]
        assert request.status is RequestStatus.DRAFT
        assert request.body_preview is not None
        assert len(request.body_preview) < BODY_PREVIEW_MAX_CHARS

    def test_5000_positions_summarized_not_full_list(self) -> None:
        package = _package(5000, long=True)
        assert len(", ".join(package.position_numbers)) > POSITIONS_LIST_MAX_CHARS
        (_, body), _ = _render(5000, long=True)
        for p in package.position_numbers[:POSITIONS_LIST_SHOWN]:
            assert p in body
        assert package.position_numbers[POSITIONS_LIST_SHOWN] not in body


# ---------------------------------------------------------------------------
# 2. ~470 positions must still render fully (threshold not too early)
# ---------------------------------------------------------------------------


class TestMediumPackageFullListing:
    def test_470_positions_all_listed_and_under_8000(self) -> None:
        package = _package(470)
        joined = ", ".join(package.position_numbers)
        assert len(joined) < POSITIONS_LIST_MAX_CHARS
        (_, body), _ = _render(470)
        assert len(body) < BODY_PREVIEW_MAX_CHARS
        for p in package.position_numbers:
            assert p in body
        assert " … sowie" not in body


# ---------------------------------------------------------------------------
# 3. Summarized body keeps structure: token link + German summary line
# ---------------------------------------------------------------------------


class TestSummarizedBodyStructure:
    def test_token_link_and_german_summary_present(self) -> None:
        package = _package(5000, long=True)
        supplier = _supplier()
        request = create_price_request(
            tender_id=TENDER_ID,
            package=package,
            supplier=supplier,
            disclosed_positions=package.position_numbers,
        )
        _subject, body = render_price_request_email(
            supplier, package, request, tender_title=TENDER_TITLE
        )
        assert f"https://angebote.certus.example.com/r/{request.token}" in body
        assert " … sowie" in body
        assert "4.988 weitere Positionen (insgesamt 5.000)" in body

    def test_summarized_body_keeps_rest_of_structure(self) -> None:
        package = _package(5000, long=True)
        supplier = _supplier()
        request = create_price_request(
            tender_id=TENDER_ID,
            package=package,
            supplier=supplier,
            disclosed_positions=package.position_numbers,
            due_at=utc_now() + timedelta(days=14),
        )
        subject, body = render_price_request_email(
            supplier, package, request, tender_title=TENDER_TITLE
        )
        assert "Sehr geehrte/r Max Mustermann" in body
        assert f"Ausschreibung: {TENDER_TITLE}" in body
        assert "Gewerk: Elektroinstallation (Elektrotechnik)" in body
        assert "Abgabefrist:" in body
        assert "Mit freundlichen Grüßen" in body
        assert "Bauvorhaben Linz" in subject
