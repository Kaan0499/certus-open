"""T04 outreach tests."""

from __future__ import annotations

import string
from datetime import datetime, timedelta

import pytest

from domains.construction.outreach import (
    Outbox,
    OutboxEntry,
    ReminderCadence,
    build_price_requests_for_package_set,
    dispatch_request,
    render_price_request_email,
)
from domains.construction.supplier_match import (
    PriceRequestError,
    create_price_request,
    is_token_expired,
)
from spec.contracts.base import utc_now
from spec.contracts.packaging import PackageLine, Trade, TradePackage, TradePackageSet
from spec.contracts.supplier import (
    PriceRequest,
    RequestStatus,
    Supplier,
    SupplierMatch,
)

# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------


def _make_supplier(
    supplier_id: str = "sup_abc",
    name: str = "Acme GmbH",
    email: str = "acme@example.com",
    contact_person: str = "Max Mustermann",
    active: bool = True,
) -> Supplier:
    return Supplier(
        supplier_id=supplier_id,
        name=name,
        email=email,
        contact_person=contact_person,
        active=active,
    )


def _make_package(
    package_id: str = "pkg_001",
    trade: Trade = Trade.ELEKTRO,
    name: str = "Elektroinstallation",
    position_numbers: list[str] | None = None,
) -> TradePackage:
    if position_numbers is None:
        position_numbers = ["01", "02", "03"]
    return TradePackage(
        package_id=package_id,
        tender_id="tnd_001",
        trade=trade,
        name=name,
        lines=[PackageLine(position_number=p) for p in position_numbers],
    )


def _make_match(package_id: str = "pkg_001", supplier_id: str = "sup_abc") -> SupplierMatch:
    return SupplierMatch(package_id=package_id, supplier_id=supplier_id, score=0.8)


def _make_request(
    tender_id: str = "tnd_001",
    package_id: str = "pkg_001",
    supplier_id: str = "sup_abc",
    status: RequestStatus = RequestStatus.DRAFT,
    due_at: datetime | None = None,
    created_at: datetime | None = None,
    sent_at: datetime | None = None,
) -> PriceRequest:
    now = created_at or utc_now()
    effective_due = due_at if due_at is not None else now + timedelta(days=30)
    effective_sent = sent_at
    effective_status = status
    if effective_status != RequestStatus.DRAFT and effective_sent is None:
        effective_sent = now
    return PriceRequest(
        tender_id=tender_id,
        package_id=package_id,
        supplier_id=supplier_id,
        status=effective_status,
        created_at=now,
        due_at=effective_due,
        sent_at=effective_sent,
    )


def _make_entry(
    request: PriceRequest | None = None,
    status: RequestStatus = RequestStatus.DRAFT,
    dispatched_at: datetime | None = None,
    reminder_count: int = 0,
    next_reminder_at: datetime | None = None,
) -> OutboxEntry:
    if request is None:
        request = _make_request()
    return OutboxEntry(
        request=request,
        rendered_subject="Test Subject",
        rendered_body="Test Body",
        dispatched_at=dispatched_at,
        status=status,
        reminder_count=reminder_count,
        next_reminder_at=next_reminder_at,
    )


# --------------------------------------------------------------------------
# 1. Token tests
# --------------------------------------------------------------------------


class TestTokenLengthMinimum:
    def test_token_length_minimum(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        req = create_price_request(
            tender_id="tnd_001",
            package=package,
            supplier=supplier,
        )
        assert len(req.token) >= 32


class TestTokenUniqueness:
    def test_token_uniqueness(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        tokens = set()
        for _ in range(50):
            req = create_price_request(
                tender_id="tnd_001",
                package=package,
                supplier=supplier,
            )
            assert req.token not in tokens, f"Duplicate token: {req.token}"
            tokens.add(req.token)
        assert len(tokens) == 50


class TestTokenFormat:
    def test_token_format(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        req = create_price_request(
            tender_id="tnd_001",
            package=package,
            supplier=supplier,
        )
        allowed = set(string.ascii_letters + string.digits + "-_")
        assert all(c in allowed for c in req.token)


# --------------------------------------------------------------------------
# 2. disclosed_positions tests
# --------------------------------------------------------------------------


class TestDisclosedPositions:
    def test_disclosed_positions_subset(self) -> None:
        supplier = _make_supplier()
        package = _make_package(position_numbers=["01", "02", "03"])
        req = create_price_request(
            tender_id="tnd_001",
            package=package,
            supplier=supplier,
            disclosed_positions=["01", "02"],
        )
        assert req.disclosed_positions == ["01", "02"]

    def test_disclosed_positions_all_positions(self) -> None:
        supplier = _make_supplier()
        package = _make_package(position_numbers=["01", "02", "03"])
        req = create_price_request(
            tender_id="tnd_001",
            package=package,
            supplier=supplier,
            disclosed_positions=["01", "02", "03"],
        )
        assert req.disclosed_positions == ["01", "02", "03"]

    def test_disclosed_positions_empty(self) -> None:
        supplier = _make_supplier()
        package = _make_package(position_numbers=["01", "02", "03"])
        req = create_price_request(
            tender_id="tnd_001",
            package=package,
            supplier=supplier,
            disclosed_positions=[],
        )
        assert req.disclosed_positions == []

    def test_disclosed_positions_not_subset(self) -> None:
        supplier = _make_supplier()
        package = _make_package(position_numbers=["01", "02", "03"])
        with pytest.raises(PriceRequestError, match="not in package"):
            create_price_request(
                tender_id="tnd_001",
                package=package,
                supplier=supplier,
                disclosed_positions=["01", "04"],
            )

    def test_disclosed_positions_duplicates(self) -> None:
        supplier = _make_supplier()
        package = _make_package(position_numbers=["01", "02", "03"])
        with pytest.raises(Exception):
            create_price_request(
                tender_id="tnd_001",
                package=package,
                supplier=supplier,
                disclosed_positions=["01", "01"],
            )


# --------------------------------------------------------------------------
# 3. estimated_value exclusion
# --------------------------------------------------------------------------


class TestEstimatedValueExclusion:
    def test_estimated_value_not_in_body(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        package.estimated_value = 123456.78
        request = _make_request()
        _, body = render_price_request_email(
            supplier=supplier,
            package=package,
            request=request,
            tender_title="Test Tender",
        )
        assert "123456" not in body
        assert "estimated_value" not in body


# --------------------------------------------------------------------------
# 4. Status transition tests
# --------------------------------------------------------------------------


class TestStatusTransitions:
    def test_draft_to_sent_requires_sent_at(self) -> None:
        request = _make_request()
        outbox = Outbox()
        entry = _make_entry(request=request)
        outbox.add(entry)

        with pytest.raises(PriceRequestError, match="sent_at"):
            dispatch_request(outbox, request.request_id, sent_at=None)

    def test_draft_to_sent_with_sent_at(self) -> None:
        request = _make_request()
        outbox = Outbox()
        entry = _make_entry(request=request)
        outbox.add(entry)

        now = utc_now()
        dispatch_request(outbox, request.request_id, sent_at=now)
        assert outbox.get_by_request_id(request.request_id).status == RequestStatus.SENT
        assert outbox.get_by_request_id(request.request_id).dispatched_at == now

    def test_non_contactable_supplier_raises(self) -> None:
        supplier = _make_supplier(email=None, active=True)
        package = _make_package()
        with pytest.raises(PriceRequestError, match="not contactable"):
            create_price_request(
                tender_id="tnd_001",
                package=package,
                supplier=supplier,
            )


# --------------------------------------------------------------------------
# 5. Outbox tests
# --------------------------------------------------------------------------


class TestOutbox:
    def test_outbox_add_and_get(self) -> None:
        request = _make_request()
        outbox = Outbox()
        entry = _make_entry(request=request)
        outbox.add(entry)
        assert outbox.get_by_request_id(request.request_id) is entry

    def test_outbox_get_by_supplier(self) -> None:
        req1 = _make_request(supplier_id="sup_1")
        req2 = _make_request(supplier_id="sup_2")
        outbox = Outbox()
        outbox.add(_make_entry(request=req1))
        outbox.add(_make_entry(request=req2))
        result = outbox.get_by_supplier("sup_1")
        assert len(result) == 1
        assert result[0].request.supplier_id == "sup_1"

    def test_outbox_get_by_package(self) -> None:
        req1 = _make_request(package_id="pkg_1")
        req2 = _make_request(package_id="pkg_2")
        outbox = Outbox()
        outbox.add(_make_entry(request=req1))
        outbox.add(_make_entry(request=req2))
        result = outbox.get_by_package("pkg_1")
        assert len(result) == 1
        assert result[0].request.package_id == "pkg_1"

    def test_outbox_get_pending(self) -> None:
        req_draft = _make_request()
        req_sent = _make_request()
        req_responded = _make_request()
        outbox = Outbox()
        outbox.add(_make_entry(request=req_draft, status=RequestStatus.DRAFT))
        outbox.add(_make_entry(request=req_sent, status=RequestStatus.SENT))
        outbox.add(_make_entry(request=req_responded, status=RequestStatus.RESPONDED))
        pending = outbox.get_pending()
        assert len(pending) == 1
        assert pending[0].request.request_id == req_sent.request_id

    def test_outbox_get_expired(self) -> None:
        now = utc_now()
        created = now - timedelta(days=2)
        req_expired = _make_request(
            due_at=now - timedelta(hours=1),
            created_at=created,
        )
        req_not_expired = _make_request(
            due_at=now + timedelta(hours=1),
            created_at=created,
        )
        req_no_due = _make_request(
            due_at=None,
            created_at=created,
        )
        outbox = Outbox()
        outbox.add(_make_entry(request=req_expired, status=RequestStatus.SENT))
        outbox.add(_make_entry(request=req_not_expired, status=RequestStatus.SENT))
        outbox.add(_make_entry(request=req_no_due, status=RequestStatus.SENT))
        expired = outbox.get_expired(now)
        assert len(expired) == 1
        assert expired[0].request.request_id == req_expired.request_id

    def test_outbox_status_transitions(self) -> None:
        request = _make_request()
        outbox = Outbox()
        outbox.add(_make_entry(request=request))
        rid = request.request_id

        now = utc_now()
        outbox.mark_sent(rid, now)
        assert outbox.get_by_request_id(rid).status == RequestStatus.SENT

        outbox.mark_opened(rid)
        assert outbox.get_by_request_id(rid).status == RequestStatus.OPENED

        outbox.mark_responded(rid)
        assert outbox.get_by_request_id(rid).status == RequestStatus.RESPONDED


# --------------------------------------------------------------------------
# 6. Reminder cadence tests
# --------------------------------------------------------------------------


class TestReminderCadence:
    def test_reminder_not_due_initially(self) -> None:
        cadence = ReminderCadence()
        now = utc_now()
        entry = _make_entry(
            status=RequestStatus.SENT,
            dispatched_at=now,
        )
        assert not cadence.is_due(entry, now)

    def test_reminder_due_after_first_interval(self) -> None:
        cadence = ReminderCadence(first_reminder_hours=24.0)
        dispatched = utc_now()
        entry = _make_entry(
            status=RequestStatus.SENT,
            dispatched_at=dispatched,
        )
        later = dispatched + timedelta(hours=24)
        assert cadence.is_due(entry, later)

    def test_reminder_interval_respect(self) -> None:
        cadence = ReminderCadence(first_reminder_hours=24.0, reminder_interval_hours=48.0)
        dispatched = utc_now()
        next_rem = dispatched + timedelta(hours=72)
        entry = _make_entry(
            status=RequestStatus.SENT,
            dispatched_at=dispatched,
            reminder_count=1,
            next_reminder_at=next_rem,
        )
        assert cadence.is_due(entry, next_rem)
        too_early = next_rem - timedelta(hours=1)
        assert not cadence.is_due(entry, too_early)

    def test_reminder_max_count(self) -> None:
        cadence = ReminderCadence(max_reminders=3)
        dispatched = utc_now()
        entry = _make_entry(
            status=RequestStatus.SENT,
            dispatched_at=dispatched,
            reminder_count=3,
        )
        later = dispatched + timedelta(hours=100)
        assert not cadence.is_due(entry, later)

    def test_reminder_not_due_after_response(self) -> None:
        cadence = ReminderCadence()
        now = utc_now()
        entry = _make_entry(
            status=RequestStatus.RESPONDED,
            dispatched_at=now - timedelta(hours=100),
        )
        assert not cadence.is_due(entry, now + timedelta(hours=100))


# --------------------------------------------------------------------------
# 7. Email rendering tests
# --------------------------------------------------------------------------


class TestEmailRendering:
    def test_email_subject_contains_tender(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        request = _make_request()
        subject, _ = render_price_request_email(
            supplier, package, request, tender_title="Meine Ausschreibung"
        )
        assert "Meine Ausschreibung" in subject

    def test_email_body_contains_token_link(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        request = _make_request()
        _, body = render_price_request_email(supplier, package, request, tender_title="Tender")
        assert f"https://angebote.certus.example.com/r/{request.token}" in body

    def test_email_body_contains_positions(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        request = _make_request()
        request.disclosed_positions = ["01", "02"]
        _, body = render_price_request_email(supplier, package, request, tender_title="Tender")
        assert "01" in body
        assert "02" in body

    def test_email_body_no_estimated_value(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        package.estimated_value = 999999
        request = _make_request()
        _, body = render_price_request_email(supplier, package, request, tender_title="Tender")
        assert "999999" not in body
        assert "estimated_value" not in body

    def test_email_body_greeting_with_contact(self) -> None:
        supplier = _make_supplier(contact_person="Max Mustermann")
        package = _make_package()
        request = _make_request()
        _, body = render_price_request_email(supplier, package, request, tender_title="Tender")
        assert "Max Mustermann" in body

    def test_email_body_greeting_without_contact(self) -> None:
        supplier = _make_supplier(contact_person=None)
        package = _make_package()
        request = _make_request()
        _, body = render_price_request_email(supplier, package, request, tender_title="Tender")
        assert "Sehr geehrte Damen und Herren" in body

    def test_email_body_contains_due_date(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        now = utc_now()
        request = _make_request(
            due_at=now + timedelta(days=7),
            created_at=now,
        )
        _, body = render_price_request_email(supplier, package, request, tender_title="Tender")
        assert "Abgabefrist" in body

    def test_email_body_no_due_date(self) -> None:
        supplier = _make_supplier()
        package = _make_package()
        request = _make_request()
        request.due_at = None
        _, body = render_price_request_email(supplier, package, request, tender_title="Tender")
        assert "Abgabefrist" not in body


# --------------------------------------------------------------------------
# 8. Package set tests
# --------------------------------------------------------------------------


class TestPackageSet:
    def test_build_for_package_set(self) -> None:
        pkg1 = _make_package(package_id="pkg_1", position_numbers=["01", "02"])
        pkg2 = _make_package(package_id="pkg_2", position_numbers=["03", "04"])
        supplier = _make_supplier()
        matches1 = [_make_match(package_id="pkg_1", supplier_id=supplier.supplier_id)]
        matches2 = [_make_match(package_id="pkg_2", supplier_id=supplier.supplier_id)]

        package_set = TradePackageSet(
            tender_id="tnd_001",
            packages=[pkg1, pkg2],
        )

        result = build_price_requests_for_package_set(
            package_set=package_set,
            all_matches=[matches1, matches2],
            suppliers=[supplier],
            tender_id="tnd_001",
            tender_title="Test Tender",
        )

        assert isinstance(result, dict)
        assert "pkg_1" in result
        assert "pkg_2" in result

    def test_build_for_package_set_covers_all_packages(self) -> None:
        pkg1 = _make_package(package_id="pkg_1", position_numbers=["01", "02"])
        pkg2 = _make_package(package_id="pkg_2", position_numbers=["03", "04"])
        pkg3 = _make_package(package_id="pkg_3", position_numbers=["05", "06"])
        supplier = _make_supplier()

        package_set = TradePackageSet(
            tender_id="tnd_001",
            packages=[pkg1, pkg2, pkg3],
        )

        all_matches = [
            [_make_match(package_id="pkg_1", supplier_id=supplier.supplier_id)],
            [_make_match(package_id="pkg_2", supplier_id=supplier.supplier_id)],
            [_make_match(package_id="pkg_3", supplier_id=supplier.supplier_id)],
        ]

        result = build_price_requests_for_package_set(
            package_set=package_set,
            all_matches=all_matches,
            suppliers=[supplier],
            tender_id="tnd_001",
            tender_title="Test Tender",
        )

        assert len(result) == 3
        for pkg in package_set.packages:
            assert pkg.package_id in result
            assert len(result[pkg.package_id]) >= 1


# --------------------------------------------------------------------------
# 9. Expired token tests
# --------------------------------------------------------------------------


class TestIsTokenExpired:
    def test_is_token_expired(self) -> None:
        now = utc_now()
        created = now - timedelta(days=2)
        req = _make_request(
            due_at=now - timedelta(hours=1),
            created_at=created,
        )
        assert is_token_expired(req, now) is True

    def test_is_token_expired_no_due(self) -> None:
        req = _make_request(due_at=None)
        now = utc_now()
        assert is_token_expired(req, now) is False
