"""Overnight-testing Task 3: outreach/dispatcher gap-fill.

Covers domains/construction/outreach/dispatcher.py lines that the baseline
suite left uncovered: Outbox lifecycle transitions (get_expired, mark_opened,
mark_responded, mark_declined, mark_expired, record_reminder), ReminderCadence
branches, dispatch_request guards, and email-rendering variants.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from domains.construction.outreach import (
    Outbox,
    OutboxEntry,
    ReminderCadence,
    build_price_requests_for_package_set,
    dispatch_request,
    render_price_request_email,
)
from domains.construction.supplier_match import PriceRequestError, create_price_request
from spec.contracts.base import utc_now
from spec.contracts.packaging import PackageLine, Trade, TradePackage, TradePackageSet
from spec.contracts.supplier import (
    PriceRequest,
    RequestStatus,
    Supplier,
    SupplierMatch,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _supplier(
    supplier_id: str = "sup_1",
    contact_person: str | None = None,
    email: str = "a@b.example.com",
    active: bool = True,
) -> Supplier:
    return Supplier(
        supplier_id=supplier_id,
        name="Acme GmbH",
        email=email,
        contact_person=contact_person,
        active=active,
        trades=[Trade.ELEKTRO],
    )


def _package(package_id: str = "pkg_1", positions: list[str] | None = None) -> TradePackage:
    """One package; position numbers must be unique across a package SET
    (the TradePackageSet partition invariant forbids duplicates)."""
    if positions is None:
        positions = ["01", "02"]
    return TradePackage(
        package_id=package_id,
        tender_id="tnd_1",
        trade=Trade.ELEKTRO,
        name="Elektroinstallation",
        lines=[PackageLine(position_number=p) for p in positions],
    )


def _match(package_id: str = "pkg_1", supplier_id: str = "sup_1") -> SupplierMatch:
    return SupplierMatch(package_id=package_id, supplier_id=supplier_id, score=0.8)


def _request(
    package: TradePackage, supplier: Supplier, *, due_at=None, disclosed: list[str] | None = None
) -> PriceRequest:
    req = create_price_request(
        tender_id="tnd_1",
        package=package,
        supplier=supplier,
        disclosed_positions=disclosed if disclosed is not None else ["01", "02"],
    )
    if due_at is not None:
        # PriceRequest validates due_at >= created_at; push created_at back
        # so past-due scenarios are legal.
        req.created_at = due_at - timedelta(days=60)
        req.due_at = due_at
    return req


def _entry(
    package_id: str = "pkg_1", supplier_id: str = "sup_1", request_id: str = "req_1", *, due_at=None
) -> OutboxEntry:
    package = _package(package_id)
    supplier = _supplier(supplier_id)
    req = _request(package, supplier, due_at=due_at)
    req.request_id = request_id
    return OutboxEntry(
        request=req, rendered_subject="Preisanfrage", rendered_body="Sehr geehrte..."
    )


class TestOutboxLifecycle:
    def test_get_expired_filters_sent_and_due(self):
        outbox = Outbox()
        past = utc_now() - timedelta(hours=1)
        future = utc_now() + timedelta(days=30)
        e_due = _entry(due_at=past)
        e_future = _entry(
            package_id="pkg_2", supplier_id="sup_2", request_id="req_2", due_at=future
        )
        outbox.add(e_due)
        outbox.add(e_future)
        outbox.mark_sent("req_1", utc_now())
        outbox.mark_sent("req_2", utc_now())
        expired = outbox.get_expired(utc_now())
        assert [e.request.request_id for e in expired] == ["req_1"]

    def test_get_expired_ignores_non_sent(self):
        outbox = Outbox()
        past = utc_now() - timedelta(hours=1)
        e = _entry(due_at=past)  # still DRAFT
        outbox.add(e)
        assert outbox.get_expired(utc_now()) == []

    def test_mark_opened_responded_declined_expired(self):
        outbox = Outbox()
        e = _entry()
        outbox.add(e)
        outbox.mark_sent("req_1", utc_now())
        outbox.mark_opened("req_1")
        assert e.status is RequestStatus.OPENED
        outbox.mark_responded("req_1")
        assert e.status is RequestStatus.RESPONDED
        e2 = _entry(request_id="req_3")
        outbox.add(e2)
        outbox.mark_sent("req_3", utc_now())
        outbox.mark_declined("req_3")
        assert e2.status is RequestStatus.DECLINED
        e3 = _entry(request_id="req_4")
        outbox.add(e3)
        outbox.mark_sent("req_4", utc_now())
        outbox.mark_expired("req_4", utc_now())
        assert e3.status is RequestStatus.EXPIRED

    def test_record_reminder_increments_and_clears_next(self):
        outbox = Outbox()
        e = _entry()
        e.next_reminder_at = utc_now() + timedelta(hours=1)
        outbox.add(e)
        outbox.mark_sent("req_1", utc_now())
        outbox.record_reminder("req_1", utc_now())
        assert e.reminder_count == 1
        assert e.next_reminder_at is None

    def test_get_by_supplier_and_package(self):
        outbox = Outbox()
        outbox.add(_entry())
        outbox.add(_entry(package_id="pkg_2", supplier_id="sup_2", request_id="req_2"))
        assert len(outbox.get_by_supplier("sup_1")) == 1
        assert len(outbox.get_by_package("pkg_2")) == 1
        assert len(outbox.get_by_package("pkg_9")) == 0

    def test_get_pending_only_sent_or_opened(self):
        outbox = Outbox()
        e = _entry()
        e2 = _entry(package_id="pkg_2", supplier_id="sup_2", request_id="req_2")
        e3 = _entry(package_id="pkg_3", supplier_id="sup_3", request_id="req_3")
        outbox.add(e)
        outbox.add(e2)
        outbox.add(e3)
        outbox.mark_sent("req_1", utc_now())
        outbox.mark_opened("req_2")
        pending = {en.request.request_id for en in outbox.get_pending()}
        assert pending == {"req_1", "req_2"}


class TestReminderCadence:
    def _sent_entry(self, *, dispatched_at, reminder_count=0, next_at=None) -> OutboxEntry:
        outbox = Outbox()
        e = _entry()
        e.reminder_count = reminder_count
        e.next_reminder_at = next_at
        outbox.add(e)
        outbox.mark_sent("req_1", dispatched_at)
        return e

    def test_not_due_when_not_sent(self):
        outbox = Outbox()
        e = _entry()
        outbox.add(e)  # DRAFT, no dispatched_at
        cadence = ReminderCadence(first_reminder_hours=24.0)
        assert cadence.is_due(e, utc_now()) is False

    def test_not_due_when_dispatched_at_missing(self):
        e = self._sent_entry(dispatched_at=None)
        cadence = ReminderCadence(first_reminder_hours=24.0)
        assert cadence.is_due(e, utc_now()) is False

    def test_first_reminder_due_after_interval(self):
        now = utc_now()
        e = self._sent_entry(dispatched_at=now - timedelta(hours=25))
        cadence = ReminderCadence(first_reminder_hours=24.0)
        assert cadence.is_due(e, now) is True

    def test_first_reminder_not_due_before_interval(self):
        now = utc_now()
        e = self._sent_entry(dispatched_at=now - timedelta(hours=1))
        cadence = ReminderCadence(first_reminder_hours=24.0)
        assert cadence.is_due(e, now) is False

    def test_subsequent_reminder_requires_next_at(self):
        now = utc_now()
        e = self._sent_entry(dispatched_at=now, reminder_count=1, next_at=None)
        cadence = ReminderCadence(reminder_interval_hours=48.0)
        assert cadence.is_due(e, now) is False

    def test_subsequent_reminder_due_at_next_at(self):
        now = utc_now()
        e = self._sent_entry(
            dispatched_at=now, reminder_count=1, next_at=now - timedelta(minutes=5)
        )
        cadence = ReminderCadence(reminder_interval_hours=48.0)
        assert cadence.is_due(e, now) is True

    def test_max_reminders_blocks(self):
        now = utc_now()
        e = self._sent_entry(dispatched_at=now - timedelta(hours=200), reminder_count=3)
        cadence = ReminderCadence(max_reminders=3)
        assert cadence.is_due(e, now) is False

    def test_next_reminder_time_errors(self):
        now = utc_now()
        cadence = ReminderCadence()
        e0 = self._sent_entry(dispatched_at=None)
        with pytest.raises(ValueError):
            cadence.next_reminder_time(e0, now)
        e1 = self._sent_entry(dispatched_at=now, reminder_count=1, next_at=None)
        with pytest.raises(ValueError):
            cadence.next_reminder_time(e1, now)


class TestDispatchGuards:
    def test_dispatch_requires_draft(self):
        outbox = Outbox()
        e = _entry()
        outbox.add(e)
        outbox.mark_sent("req_1", utc_now())
        with pytest.raises(PriceRequestError):
            dispatch_request(outbox, "req_1", utc_now())

    def test_dispatch_requires_sent_at(self):
        outbox = Outbox()
        outbox.add(_entry())
        with pytest.raises(PriceRequestError):
            dispatch_request(outbox, "req_1", None)

    def test_dispatch_happy_path_sets_sent(self):
        outbox = Outbox()
        e = _entry()
        outbox.add(e)
        now = utc_now()
        dispatch_request(outbox, "req_1", now)
        assert e.status is RequestStatus.SENT
        assert e.dispatched_at == now

    def test_unknown_request_keyerror(self):
        outbox = Outbox()
        with pytest.raises(KeyError):
            outbox.mark_sent("req_nope", utc_now())


class TestEmailRendering:
    def test_greeting_with_contact_person(self):
        subject, body = render_price_request_email(
            _supplier(contact_person="Max Mustermann"),
            _package(),
            _request(_package(), _supplier(contact_person="Max Mustermann")),
            "Bauvorhaben Linz",
        )
        assert "Max Mustermann" in body
        assert "Bauvorhaben Linz" in subject

    def test_default_greeting_without_contact(self):
        _subject, body = render_price_request_email(
            _supplier(contact_person=None),
            _package(),
            _request(_package(), _supplier()),
            "Bauvorhaben Linz",
        )
        assert "Sehr geehrte Damen und Herren" in body

    def test_due_date_and_disclosed_positions(self):
        now = utc_now()
        due = now + timedelta(days=14)
        req = _request(_package(), _supplier(), due_at=due)
        _subject, body = render_price_request_email(
            _supplier(),
            _package(),
            req,
            "Bauvorhaben Linz",
        )
        assert "Abgabefrist:" in body
        assert "01" in body and "02" in body
        assert "https://angebote.certus.example.com/r/" in body

    def test_no_disclosed_positions_renders_keine(self):
        req = create_price_request(
            tender_id="tnd_1",
            package=_package(),
            supplier=_supplier(),
            disclosed_positions=None,
        )
        _subject, body = render_price_request_email(
            _supplier(),
            _package(),
            req,
            "Bauvorhaben Linz",
        )
        assert "keine" in body


class TestBuildPriceRequestsForPackageSet:
    def test_builds_all_packages(self):
        pkg1 = _package("pkg_1", positions=["01", "02"])
        pkg2 = _package("pkg_2", positions=["03", "04"])
        suppliers = [_supplier("sup_1"), _supplier("sup_2", contact_person="Susi")]
        matches = [
            [_match("pkg_1", "sup_1"), _match("pkg_1", "sup_2")],
            [_match("pkg_2", "sup_1")],
        ]
        pset = TradePackageSet(tender_id="tnd_1", packages=[pkg1, pkg2], unassigned=[])
        result = build_price_requests_for_package_set(
            pset,
            matches,
            suppliers,
            "tnd_1",
            "Bauvorhaben Linz",
        )
        assert set(result.keys()) == {"pkg_1", "pkg_2"}
        assert len(result["pkg_1"]) == 2
        assert len(result["pkg_2"]) == 1

    def test_non_contactable_supplier_skipped(self):
        inactive = _supplier("sup_off", email="off@example.example.com", active=False)
        pkg = _package()
        pset = TradePackageSet(tender_id="tnd_1", packages=[pkg], unassigned=[])
        matches = [[_match("pkg_1", "sup_off")]]
        with pytest.raises(PriceRequestError):
            build_price_requests_for_package_set(
                pset,
                matches,
                [inactive],
                "tnd_1",
                "Bauvorhaben Linz",
            )
