"""T04-adapter: dispatch_for_tender integration tests."""

from __future__ import annotations

from datetime import timedelta

from domains.construction.outreach import (
    ReminderCadence,
    dispatch_for_tender,
)
from domains.construction.outreach.dispatcher import RequestStatus
from domains.construction.supplier_match.repository import SupplierRepository
from spec.contracts.base import utc_now
from spec.contracts.packaging import PackageLine, Trade, TradePackage, TradePackageSet
from spec.contracts.supplier import Supplier
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    Position,
    StructuredTender,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_supplier(
    supplier_id: str,
    trades: list[Trade],
    contact_person: str | None = None,
    email: str = "test@example.com",
    active: bool = True,
) -> Supplier:
    return Supplier(
        supplier_id=supplier_id,
        name=f"Supplier {supplier_id}",
        email=email,
        contact_person=contact_person,
        active=active,
        trades=trades,
    )


def _make_package(
    package_id: str,
    trade: Trade,
    position_numbers: list[str],
    name: str | None = None,
) -> TradePackage:
    return TradePackage(
        package_id=package_id,
        tender_id="tnd_001",
        trade=trade,
        name=name or f"Package {package_id}",
        lines=[PackageLine(position_number=p) for p in position_numbers],
    )


def _make_tender(
    tender_id: str = "tnd_001",
    title: str = "Test Tender",
    positions: list[str] | None = None,
) -> StructuredTender:
    pos_list = positions or ["01.01.01.01.01", "01.01.01.01.02"]
    tender_positions = []
    for p in pos_list:
        parts = p.rstrip("ABCD").split(".")
        h, o, line, u = parts[0], parts[1], parts[2], parts[3]
        ordinal = parts[4] if len(parts) > 4 else "01"
        index = p[-1] if p[-1].isalpha() else None
        tender_positions.append(
            Position(
                hauptgruppe=h,
                obergruppe=o,
                leistungsgruppe=line,
                unterleistungsgruppe=u,
                ordinal=ordinal,
                index=index,
                kurztext=f"Pos {p}",
                quantity=1,
                unit="m2",
            )
        )

    hierarchy_nodes = [
        HierarchyNode(level=HierarchyLevel.HAUPTGRUPPE, path=("01",), bezeichnung="H1"),
        HierarchyNode(level=HierarchyLevel.OBERGRUPPE, path=("01", "01"), bezeichnung="O1"),
        HierarchyNode(
            level=HierarchyLevel.LEISTUNGSGRUPPE,
            path=("01", "01", "01"),
            bezeichnung="L1",
        ),
        HierarchyNode(
            level=HierarchyLevel.UNTERLEISTUNGSGRUPPE,
            path=("01", "01", "01", "01"),
            bezeichnung="ULG1",
        ),
    ]

    return StructuredTender(
        tender_id=tender_id,
        title=title,
        source_document_id="doc_001",
        hierarchy=Hierarchy(nodes=hierarchy_nodes),
        positions=tender_positions,
    )


def _make_repository(*suppliers: Supplier) -> SupplierRepository:
    repo = SupplierRepository()
    for s in suppliers:
        repo.create(s)
    return repo


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_dispatch_for_tender_basic() -> None:
    """Two positions, one package, two suppliers (one matching trade)."""
    pos_a = "01.01.01.01.01"
    pos_b = "01.01.01.01.02"

    supplier_match = _make_supplier("sup_match", trades=[Trade.ELEKTRO], contact_person="Max")
    supplier_no_match = _make_supplier("sup_no_match", trades=[Trade.BETON])

    tender = _make_tender(positions=[pos_a, pos_b])
    package = _make_package("pkg_01", Trade.ELEKTRO, [pos_a, pos_b])
    pkg_set = TradePackageSet(tender_id="tnd_001", packages=[package])
    repo = _make_repository(supplier_match, supplier_no_match)

    outbox = dispatch_for_tender(tender, pkg_set, repo)

    entries = list(outbox._entries.values())
    assert len(entries) == 1
    assert entries[0].request.supplier_id == "sup_match"
    assert entries[0].status == RequestStatus.DRAFT
    assert "https://angebote.certus.example.com/r/" in entries[0].rendered_body


def test_dispatch_for_tender_multiple_packages() -> None:
    """Three packages, different trades, suppliers covering different trades."""
    pkg1 = _make_package("pkg_1", Trade.ELEKTRO, ["01.01.01.01.01"], name="Elektro")
    pkg2 = _make_package("pkg_2", Trade.HEIZUNG, ["01.01.01.01.02"], name="Heizung")
    pkg3 = _make_package("pkg_3", Trade.SANITAER, ["01.01.01.01.03"], name="Sanitaer")

    s_elektro = _make_supplier("sup_e", trades=[Trade.ELEKTRO])
    s_heizung = _make_supplier("sup_h", trades=[Trade.HEIZUNG])
    s_sanitaer = _make_supplier("sup_s", trades=[Trade.SANITAER])

    tender = _make_tender(positions=["01.01.01.01.01", "01.01.01.01.02", "01.01.01.01.03"])
    pkg_set = TradePackageSet(tender_id="tnd_001", packages=[pkg1, pkg2, pkg3])
    repo = _make_repository(s_elektro, s_heizung, s_sanitaer)

    outbox = dispatch_for_tender(tender, pkg_set, repo)

    pkg1_entries = outbox.get_by_package("pkg_1")
    pkg2_entries = outbox.get_by_package("pkg_2")
    pkg3_entries = outbox.get_by_package("pkg_3")

    assert len(pkg1_entries) == 1
    assert pkg1_entries[0].request.supplier_id == "sup_e"

    assert len(pkg2_entries) == 1
    assert pkg2_entries[0].request.supplier_id == "sup_h"

    assert len(pkg3_entries) == 1
    assert pkg3_entries[0].request.supplier_id == "sup_s"


def test_dispatch_for_tender_disclosed_positions_subset() -> None:
    """disclosed_positions on the request should be the subset passed in."""
    pos1 = "01.01.01.01.01"
    pos2 = "01.01.01.01.02"

    supplier = _make_supplier("sup_1", trades=[Trade.ELEKTRO])
    package = _make_package("pkg_1", Trade.ELEKTRO, [pos1, pos2])
    pkg_set = TradePackageSet(tender_id="tnd_001", packages=[package])
    repo = _make_repository(supplier)

    tender = _make_tender(positions=[pos1, pos2])

    outbox = dispatch_for_tender(tender, pkg_set, repo, disclosed_positions=[pos1])
    entries = list(outbox._entries.values())
    assert len(entries) == 1
    assert entries[0].request.disclosed_positions == [pos1]


def test_dispatch_for_tender_reminder_cadence_armed() -> None:
    """Every OutboxEntry has next_reminder_at set to created_at + 24h."""
    supplier = _make_supplier("sup_1", trades=[Trade.ELEKTRO])
    package = _make_package("pkg_1", Trade.ELEKTRO, ["01.01.01.01.01"])
    pkg_set = TradePackageSet(tender_id="tnd_001", packages=[package])
    repo = _make_repository(supplier)
    tender = _make_tender(positions=["01.01.01.01.01"])

    outbox = dispatch_for_tender(tender, pkg_set, repo)

    cadence = ReminderCadence()
    now = utc_now()

    for entry in outbox._entries.values():
        created = entry.request.created_at
        assert entry.next_reminder_at is not None
        assert entry.next_reminder_at == created + timedelta(hours=24)
        assert not cadence.is_due(entry, now)
        future = created + timedelta(hours=24, seconds=1)
        assert not cadence.is_due(entry, future)


def test_dispatch_for_tender_no_matching_suppliers() -> None:
    """All suppliers have wrong trades; Outbox should be empty."""
    supplier = _make_supplier("sup_1", trades=[Trade.BETON])
    package = _make_package("pkg_1", Trade.ELEKTRO, ["01.01.01.01.01"])
    pkg_set = TradePackageSet(tender_id="tnd_001", packages=[package])
    repo = _make_repository(supplier)
    tender = _make_tender(positions=["01.01.01.01.01"])

    outbox = dispatch_for_tender(tender, pkg_set, repo)
    assert len(outbox._entries) == 0


def test_dispatch_for_tender_tokenized_links() -> None:
    """Every rendered_body contains the tokenized link."""
    supplier = _make_supplier("sup_1", trades=[Trade.ELEKTRO])
    package = _make_package("pkg_1", Trade.ELEKTRO, ["01.01.01.01.01"])
    pkg_set = TradePackageSet(tender_id="tnd_001", packages=[package])
    repo = _make_repository(supplier)
    tender = _make_tender(positions=["01.01.01.01.01"])

    outbox = dispatch_for_tender(tender, pkg_set, repo)

    for entry in outbox._entries.values():
        assert "https://angebote.certus.example.com/r/" in entry.rendered_body


def test_dispatch_for_tender_estimated_value_excluded() -> None:
    """Estimated value must NOT appear in rendered_body."""
    supplier = _make_supplier("sup_1", trades=[Trade.ELEKTRO])
    package = _make_package("pkg_1", Trade.ELEKTRO, ["01.01.01.01.01"])
    package.estimated_value = 999999.99
    pkg_set = TradePackageSet(tender_id="tnd_001", packages=[package])
    repo = _make_repository(supplier)
    tender = _make_tender(positions=["01.01.01.01.01"])

    outbox = dispatch_for_tender(tender, pkg_set, repo)

    for entry in outbox._entries.values():
        assert "999999" not in entry.rendered_body
        assert "estimated_value" not in entry.rendered_body


def test_dispatch_for_tender_email_greeting() -> None:
    """Greeting uses contact_person when present, generic otherwise."""
    s_named = _make_supplier("sup_named", trades=[Trade.ELEKTRO], contact_person="Anna Meier")
    s_generic = _make_supplier("sup_generic", trades=[Trade.ELEKTRO], contact_person=None)

    pkg_named = _make_package("pkg_n", Trade.ELEKTRO, ["01.01.01.01.01"])
    pkg_generic = _make_package("pkg_g", Trade.ELEKTRO, ["01.01.01.01.02"])

    tender = _make_tender(positions=["01.01.01.01.01", "01.01.01.01.02"])
    pkg_set = TradePackageSet(tender_id="tnd_001", packages=[pkg_named, pkg_generic])
    repo = _make_repository(s_named, s_generic)

    outbox = dispatch_for_tender(tender, pkg_set, repo)

    entry_named = outbox.get_by_request_id(
        next(
            e.request.request_id
            for e in outbox._entries.values()
            if e.request.supplier_id == "sup_named"
        )
    )
    entry_generic = outbox.get_by_request_id(
        next(
            e.request.request_id
            for e in outbox._entries.values()
            if e.request.supplier_id == "sup_generic"
        )
    )

    assert "Anna Meier" in entry_named.rendered_body
    assert "Sehr geehrte/r Anna Meier" in entry_named.rendered_body
    assert "Sehr geehrte Damen und Herren" in entry_generic.rendered_body
