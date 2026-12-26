"""Seed-ingestion tests (DOMAIN_KNOWLEDGE_BASE.md v1.0 → curated corpus).

Goal phase SEED requirements, each mapped:
- veto fires on EACH newly-seeded obsolete class (parametrized)
- classify maps synonyms (§6.1 → canonical bridge)
- facility lookup by class+distance (tenant Facility data, D10 distance)
- cost ranges load (validated, confidence-tagged reference data)
Plus corpus integrity and the resolved EBV effective date (2023-08-01).
"""

from __future__ import annotations

from datetime import date

import pytest

from db.models.domain_knowledge import Facility, Regulation, RegulationClass
from domains.construction.domain_knowledge import (
    CORPUS,
    EBV_EFFECTIVE_FROM,
    SEED_CLASSES,
    classify,
    find_facilities,
    seed,
    veto,
)

EBV_ERA = date(2026, 6, 1)
PRE_EBV = date(2023, 6, 1)

OBSOLETE_CLASSES = [c for c in SEED_CLASSES if c.obsolete_from is not None]
OBSOLETE_CODES = {c.code for c in OBSOLETE_CLASSES}


class _Record:
    def __init__(self, position_text: str) -> None:
        self.position_text = position_text


# ---------------------------------------------------------------------------
# Corpus integrity
# ---------------------------------------------------------------------------


def test_ebv_effective_date_is_resolved() -> None:
    """The KB resolved the formerly-open calibration to 2023-08-01 [HIGH]."""
    assert date(2023, 8, 1) == EBV_EFFECTIVE_FROM
    ebv = [r for r in CORPUS.regulations if r.system == "EBV"]
    assert len(ebv) == 1 and ebv[0].effective_from == date(2023, 8, 1)


def test_corpus_loads_and_validates() -> None:
    """The committed corpus parses with unique natural keys and valid tags."""
    assert CORPUS.version == "1.0"
    codes = [(c.system, c.code) for c in CORPUS.classes]
    assert len(codes) == len(set(codes))
    assert all(c.confidence in {"HIGH", "MEDIUM", "LOW", "UNKNOWN"} for c in CORPUS.classes)
    # The KB's core class families are all present:
    systems = {c.system for c in CORPUS.classes}
    assert {"EBV", "LAGA/M20", "LAGA/TRB", "AltholzV", "DepV", "OEBRV"} <= systems
    ebv_codes = {c.code for c in CORPUS.classes if c.system == "EBV"}
    assert {"BM-0", "BM-0*", "BM-F1", "BM-F2", "BM-F3", "RC-1", "RC-2", "RC-3"} <= ebv_codes


def test_pcb_altholz_is_separate_category() -> None:
    """PCB-Altholz is its OWN category — never a synonym of A IV (KB §1.4)."""
    pcb = [c for c in CORPUS.classes if c.system == "AltholzV" and c.code == "PCB-Altholz"]
    a_iv = [c for c in CORPUS.classes if c.system == "AltholzV" and c.code == "A IV"]
    assert len(pcb) == 1 and len(a_iv) == 1
    assert pcb[0].code != a_iv[0].code
    # Text mentioning PCB classifies into PCB-Altholz, NOT A IV (both rows
    # are market "de" — the AltholzV/PCB rulebook is German federal law):
    result = classify("Abbruchholz PCB-Altholz Sondermüll", EBV_ERA, market="de")
    assert result.class_ == "PCB-Altholz"
    result_a_iv = classify("Balken A IV Holzschutzmittel", EBV_ERA, market="de")
    assert result_a_iv.class_ == "A IV"


# ---------------------------------------------------------------------------
# Hard veto over the full newly-seeded obsolete set
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "row",
    OBSOLETE_CLASSES,
    ids=[f"{c.system}:{c.code}" for c in [c for c in SEED_CLASSES if c.obsolete_from is not None]],
)
def test_veto_fires_on_every_seeded_obsolete_class(row) -> None:
    """EVERY seeded obsolete class hard-vetoes at an EBV-era tender date —
    in its OWN market (P1b: DE rows never veto AT records, vice versa).

    Dash-equivalent codes resolve deterministically to the longer sibling
    (OEBRV "Z-1" ≡ LAGA/M20 "Z1" — same obsolete_from, same veto), so the
    assertion is: HARD veto fires and the resolved class is itself an
    obsolete seeded class.
    """
    record = _Record(f"Abbruchmaterial {row.code} gemäß Klassifizierung")
    result = veto(record, EBV_ERA, market=row.market)
    assert result.hard is True, f"missing veto for {row.system}:{row.code}"
    assert result.veraltet is True
    assert result.class_ in OBSOLETE_CODES
    assert result.reasons and result.reasons[0].startswith("veraltet:")


@pytest.mark.parametrize(
    "row",
    OBSOLETE_CLASSES,
    ids=[f"{c.system}:{c.code}" for c in [c for c in SEED_CLASSES if c.obsolete_from is not None]],
)
def test_obsolete_class_was_valid_before_its_obsolete_date(row) -> None:
    """The SAME class at a pre-EBV tender date was in force — no veto."""
    record = _Record(f"Abbruchmaterial {row.code} gemäß Klassifizierung")
    result = veto(record, PRE_EBV, market=row.market)
    assert result.hard is False
    assert result.veraltet is False


@pytest.mark.parametrize(
    "code",
    [
        "BM-0",
        "RC-1",
        "A I",
        "A II",
        "A III",
        "A IV",
        "PCB-Altholz",
        "DK 0",
        "DK I",
        "DK II",
        "DK III",
    ],
)
def test_current_classes_never_veto(code: str) -> None:
    """Current DE-market classes (no obsolete_from) get NO veto at an
    EBV-era date (BM/RC/AltholzV/DepV rows are all tagged market: de)."""
    record = _Record(f"Entsorgung {code} gemäß Klassifizierung")
    result = veto(record, EBV_ERA, market="de")
    assert result.hard is False
    assert result.class_ == code


def test_laga_z_and_trb_obsolete_from_is_ebv_date() -> None:
    """Statute-grounded rule: pre-EBV classes obsolete_from = 2023-08-01."""
    for row in CORPUS.classes:
        if row.system in {"LAGA/M20", "LAGA/TRB", "OEBRV"}:
            assert row.obsolete_from == date(2023, 8, 1), f"{row.system}:{row.code}"
        elif row.system in {"EBV", "DepV", "AltholzV"}:
            assert row.obsolete_from is None, f"{row.system}:{row.code}"


# ---------------------------------------------------------------------------
# Synonym mapping
# ---------------------------------------------------------------------------


def test_classify_maps_synonyms_to_bridge_class() -> None:
    """A synonym term classifies identically to its canonical term (§6.1)."""
    via_synonym = classify("Abbruchmaterial im Container gestellt", EBV_ERA, market="de")
    via_canonical = classify("Bauschutt containergestellt", EBV_ERA, market="de")
    assert via_synonym.class_ == "BM-1"
    assert via_canonical.class_ == "BM-1"
    assert via_synonym.conf == via_canonical.conf
    assert via_synonym.flagged is False


def test_classify_maps_bodenaushub_synonyms() -> None:
    """Oberboden/Abraum are Bodenaushub synonyms → the BM-3 bridge class."""
    result = classify("Oberboden Abtrag und Abraum", EBV_ERA, market="de")
    assert result.class_ == "BM-3"
    assert result.flagged is False


def test_explicit_code_beats_synonym_signal() -> None:
    """When text names BOTH a synonym and an explicit (obsolete) code, the
    code's class wins — a code mention is the decisive signal."""
    result = classify("Abbruchmaterial Bauschutt Klasse Z-1 nach OeBRV-Richtlinie", EBV_ERA)
    assert result.class_ == "Z-1"
    assert result.veraltet is True


def test_longer_code_wins_substring_ties() -> None:
    """'DK III' must not substring-collapse into 'DK I'/'DK II'."""
    result = classify("Deponie DK III gemäß Klassifizierung", EBV_ERA, market="de")
    assert result.class_ == "DK III"
    result2 = classify("Deponieklassifizierung DK II", EBV_ERA, market="de")
    assert result2.class_ == "DK II"


# ---------------------------------------------------------------------------
# Cost ranges / densities / facility registers (confidence-tagged reference)
# ---------------------------------------------------------------------------


def test_cost_ranges_load_with_confidence() -> None:
    """§5.1 gate-fee ranges load validated + confidence-tagged."""
    assert len(CORPUS.cost_ranges) >= 13
    bauschutt = CORPUS.cost_range_for("BM-1")
    assert bauschutt is not None
    assert (bauschutt.eur_per_tonne_min, bauschutt.eur_per_tonne_max) == (40.0, 60.0)
    assert bauschutt.confidence == "HIGH"
    asbest = next(r for r in CORPUS.cost_ranges if "Asbest" in r.material)
    assert (asbest.eur_per_tonne_min, asbest.eur_per_tonne_max) == (300.0, 600.0)
    a_wood = CORPUS.cost_range_for("A I")
    assert a_wood is not None and a_wood.eur_per_tonne_min == -5.0  # revenue possible
    dk3 = CORPUS.cost_range_for("DK III")
    assert dk3 is not None and dk3.eur_per_tonne_max == 500.0
    assert CORPUS.cost_range_for("RC-2") is not None


def test_densities_load_with_unknown_flag() -> None:
    """§6.4 density proxies load; UNKNOWN rows keep null bounds (no guess)."""
    bauschutt = CORPUS.density_for("Bauschutt (gemischt)")
    assert bauschutt is not None and bauschutt.t_per_m3_min == 1.3
    oberboden = CORPUS.density_for("Oberboden")
    assert oberboden is not None and oberboden.confidence == "HIGH"
    unknown = CORPUS.density_for("Gewachsener Boden")
    assert unknown is not None
    assert unknown.t_per_m3_min is None and unknown.t_per_m3_max is None
    assert unknown.confidence == "UNKNOWN"
    assert CORPUS.density_for("Unbekanntes Material XYZ") is None


def test_facility_registers_reference_at_and_de() -> None:
    """§4 registers: AT + DE sources with URLs; flagged rows stay flagged."""
    regs = CORPUS.facility_registers
    assert {r.jurisdiction[:2] for r in regs} == {"AT", "DE"}
    assert all(r.url.startswith("https://") for r in regs)
    edm = next(r for r in regs if r.name == "EDM / ZAReg")
    assert edm.jurisdiction == "AT-Federal"
    lfu = next(r for r in regs if r.name.startswith("LfU"))
    assert lfu.confidence == "UNKNOWN"  # KB-typo URL kept, loudly flagged
    assert "verify" in (lfu.note or "").lower()


# ---------------------------------------------------------------------------
# DB persistence (idempotent, refreshed)
# ---------------------------------------------------------------------------


def test_seed_persists_full_corpus_idempotently(db_session) -> None:
    """Seeding twice never duplicates; every corpus row lands in the DB."""
    seed(db_session)
    seed(db_session)
    assert db_session.query(Regulation).count() == len(CORPUS.regulations)
    assert db_session.query(RegulationClass).count() == len(SEED_CLASSES)
    z = db_session.query(RegulationClass).filter(RegulationClass.system == "LAGA/M20").all()
    assert z and all(c.obsolete_from == date(2023, 8, 1) for c in z)
    pcb = db_session.query(RegulationClass).filter(RegulationClass.code == "PCB-Altholz").one()
    assert pcb.obsolete_from is None and pcb.system == "AltholzV"


def test_seed_refreshes_stale_rows(db_session) -> None:
    """An existing (stale) row converges to the committed corpus on reseed."""
    db_session.add(
        RegulationClass(
            system="LAGA/M20",
            code="Z2",
            label="stale",
            effective_from=date(2000, 1, 1),
            obsolete_from=date(2024, 1, 1),
        )
    )
    db_session.flush()
    seed(db_session)
    z2 = (
        db_session.query(RegulationClass)
        .filter(RegulationClass.system == "LAGA/M20", RegulationClass.code == "Z2")
        .one()
    )
    assert z2.label == "LAGA M20 Einbauklasse Z2"
    assert z2.obsolete_from == date(2023, 8, 1)


def test_db_backed_classify_matches_corpus(db_session) -> None:
    """The curated-table path classifies identically to the in-memory corpus
    (both restricted to the rows' own market, "de" for the BM classes)."""
    seed(db_session)
    text = "Bauschutt Recycling-Baustoff BM-1"
    from_memory = classify(text, EBV_ERA, market="de")
    from_db = classify(text, EBV_ERA, session=db_session, market="de")
    assert (from_memory.class_, from_memory.conf, from_memory.veraltet) == (
        from_db.class_,
        from_db.conf,
        from_db.veraltet,
    )


# ---------------------------------------------------------------------------
# Facility lookup by class + distance
# ---------------------------------------------------------------------------


@pytest.fixture()
def facility_rows(db_session, bootstrap_org):
    """Three tenant facilities: two nearby Deponien + one far recycler."""
    rows = [
        Facility(
            org_id=bootstrap_org,
            type="Deponie",
            classes=["DK I", "DK II"],
            lat=48.2,
            lon=16.3,
        ),
        Facility(
            org_id=bootstrap_org,
            type="Deponie",
            classes=["DK III"],
            lat=48.3,
            lon=16.4,
        ),
        Facility(
            org_id=bootstrap_org,
            type="Baustoffrecyclinganlage",
            classes=["BM-1"],
            lat=49.0,
            lon=8.5,
        ),
    ]
    db_session.add_all(rows)
    db_session.flush()
    return rows


def test_find_facilities_filters_by_class_and_distance(
    db_session, bootstrap_org, facility_rows
) -> None:
    """Only facilities accepting the class AND inside the radius are hits."""
    # Project point ~65 km (road) from F1, ~34 km from F2:
    hits = find_facilities(
        db_session, org_id=bootstrap_org, class_code="DK I", lat=48.5, lon=16.8, max_km=100
    )
    assert [h.facility.id for h in hits] == [facility_rows[0].id]
    assert hits[0].distance_km is not None and hits[0].distance_km > 0

    far = find_facilities(
        db_session, org_id=bootstrap_org, class_code="DK I", lat=48.5, lon=16.8, max_km=10
    )
    assert far == []

    wrong_class = find_facilities(
        db_session, org_id=bootstrap_org, class_code="DK III", lat=48.2, lon=16.3, max_km=80
    )
    assert [h.facility.id for h in wrong_class] == [facility_rows[1].id]


def test_find_facilities_is_tenant_scoped(db_session, bootstrap_org, facility_rows) -> None:
    """Another tenant sees none of this register (Facility.org_id boundary)."""
    other_org = "00000000-0000-0000-0000-000000000001"
    assert (
        find_facilities(db_session, org_id=other_org, class_code="DK I", lat=48.2, lon=16.3) == []
    )


def test_find_facilities_surfaces_missing_coordinates(db_session, bootstrap_org) -> None:
    """A facility without coordinates is kept (distance=None), never dropped."""
    no_coords = Facility(org_id=bootstrap_org, type="Deponie", classes=["DK I"], lat=None, lon=None)
    db_session.add(no_coords)
    db_session.flush()
    hits = find_facilities(db_session, org_id=bootstrap_org, class_code="DK I", lat=48.2, lon=16.3)
    assert len(hits) == 1
    assert hits[0].distance_km is None
