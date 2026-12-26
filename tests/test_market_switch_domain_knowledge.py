"""Market-switch tests (P1b): the domain-knowledge layer per org market.

The P1b market switch: ``classify``/``veto`` carry ``market`` ("at" default
| "de") and resolve ONLY that market's curated rows — a German EBV class can
never classify/veto an AT record and vice versa. The corpus YAML tags every
regulation + class row (EBV/LAGA/TRB/DepV/AltholzV = "de", OEBRV = "at");
the seed persists the tag and the DB path filters on it.
"""

from __future__ import annotations

from datetime import date

from db.models.domain_knowledge import Regulation, RegulationClass
from domains.construction.domain_knowledge import (
    SEED_CLASSES,
    classify,
    seed,
    veto,
)

EBV_ERA = date(2026, 6, 1)
PRE_EBV = date(2023, 6, 1)


class _Record:
    """Minimal stand-in for a vault record (exposes position_text)."""

    def __init__(self, position_text: str) -> None:
        self.position_text = position_text


# ---------------------------------------------------------------------------
# Corpus tagging (the corpus is the source of the market split)
# ---------------------------------------------------------------------------


def test_corpus_tags_every_regulation_and_class() -> None:
    """Every regulation + class row carries exactly one legal market tag."""
    from domains.construction.domain_knowledge.corpus import MARKET_TAGS

    for row in SEED_CLASSES:
        assert row.market in MARKET_TAGS, row.code
    for row in SEED_CLASSES:
        if row.system == "OEBRV":
            assert row.market == "at", row.code
        else:
            assert row.market == "de", (row.system, row.code)


# ---------------------------------------------------------------------------
# (a) market="de" finds German classes, never OEBRV
# ---------------------------------------------------------------------------


def test_classify_de_finds_german_class_not_oebrv() -> None:
    """market="de" classifies EBV/DepV texts and returns NO OEBRV class."""
    result = classify("Entsorgung BM-0 gemäß Klassifizierung", EBV_ERA, market="de")
    assert result.class_ == "BM-0"
    assert result.system == "EBV"
    assert result.flagged is False

    result_dk = classify("Deponie DK III gemäß Klassifizierung", EBV_ERA, market="de")
    assert result_dk.class_ == "DK III"

    # A pure OEBRV signal cannot classify on the German market:
    result_z = classify("Schüttgut Z 3 gemäß Klassifizierung", EBV_ERA, market="de")
    assert result_z.class_ is None
    assert result_z.flagged is True

    # Mixed text: the German class wins, never the OEBRV one.
    mixed = classify("Bauschutt BM-1 und Z 3 gemäß Klassifizierung", EBV_ERA, market="de")
    assert mixed.class_ == "BM-1"


# ---------------------------------------------------------------------------
# (b) market="at" finds OEBRV, never EBV-only classes
# ---------------------------------------------------------------------------


def test_classify_at_finds_oebrv_not_german_classes() -> None:
    """market="at" classifies OEBRV texts and returns NO EBV/LAGA/DepV class."""
    result = classify("Schüttgut Z 3 gemäß Klassifizierung", EBV_ERA, market="at")
    assert result.class_ == "Z-3"
    assert result.system == "OEBRV"
    assert result.flagged is False

    result_z1 = classify("Abbruchmaterial Bauschutt Klasse Z-1 nach OeBRV", EBV_ERA, market="at")
    assert result_z1.class_ == "Z-1"
    assert result_z1.veraltet is True  # obsolete at an EBV-era date

    # German-only classes are invisible on the Austrian market:
    for text, code in [
        ("Bauschutt Recycling-Baustoff BM-1", "BM-1"),
        ("Entsorgung BM-0 gemäß Klassifizierung", "BM-0"),
        ("Deponie DK III gemäß Klassifizierung", "DK III"),
        ("Altholz A IV", "A IV"),
    ]:
        result_de = classify(text, EBV_ERA, market="at")
        assert result_de.class_ is None, code
        assert result_de.flagged is True


# ---------------------------------------------------------------------------
# (c) the default market is "at" and behaves identically to the explicit call
# ---------------------------------------------------------------------------


def test_default_market_is_at_behavior_unchanged() -> None:
    """Calling WITHOUT market == calling with market="at" — the AT surface
    (OEBRV classification + hard veto) keeps its pre-P1b behavior."""
    texts = [
        "Schüttgut Z 3 gemäß Klassifizierung",
        "Abbruchmaterial Bauschutt Klasse Z-1 nach OeBRV-Richtlinie",
        "Bauschutt Recycling-Baustoff BM-1",
        "Abbruch- und Rueckbauarbeiten aller Art inkl. Entsorgung",
    ]
    for text in texts:
        assert classify(text, EBV_ERA) == classify(text, EBV_ERA, market="at")

    # The AT veto surface is unchanged: an OEBRV Z-class at an EBV-era date
    # hard-vetoes under the default, with the same reason format.
    verdict = veto(_Record("Abbruchmaterial Bauschutt Klasse Z-1 nach OeBRV"), EBV_ERA)
    assert verdict.hard is True
    assert verdict.class_ == "Z-1"
    assert verdict.reasons == ["veraltet:OEBRV:Z-1"]

    # And at a PRE-EBV date the Z-class was in force — no veto (unchanged).
    pre = classify("Schüttgut Z 3 gemäß Klassifizierung", PRE_EBV)
    assert pre.class_ == "Z-3"
    assert pre.veraltet is False


def test_unknown_market_falls_back_to_default_at() -> None:
    """An invalid market value never widens the row set (falls back "at")."""
    explicit_at = classify("Schüttgut Z 3 gemäß Klassifizierung", EBV_ERA, market="at")
    fallback = classify("Schüttgut Z 3 gemäß Klassifizierung", EBV_ERA, market="fr")
    assert fallback.class_ == explicit_at.class_
    assert fallback.conf == explicit_at.conf


# ---------------------------------------------------------------------------
# (d) veto filters by market the same way
# ---------------------------------------------------------------------------


def test_veto_filters_by_market() -> None:
    """A DE-only class never vetoes on "at"; an OEBRV class never on "de"."""
    de_record = _Record("Entsorgung DK III gemäß Klassifizierung")
    de_verdict = veto(de_record, EBV_ERA, market="de")
    assert de_verdict.hard is False
    assert de_verdict.class_ == "DK III"

    # Same record on the AT market: no class is derived, so no veto — and
    # crucially no classification leakage across markets.
    at_verdict = veto(de_record, EBV_ERA, market="at")
    assert at_verdict.hard is False
    assert at_verdict.class_ is None
    assert at_verdict.veraltet is False

    at_record = _Record("Abbruchmaterial Bauschutt Klasse Z-1 nach OeBRV")
    at_verdict2 = veto(at_record, EBV_ERA, market="at")
    assert at_verdict2.hard is True
    assert at_verdict2.class_ == "Z-1"

    de_verdict2 = veto(at_record, EBV_ERA, market="de")
    # The OEBRV code never leaks into the DE market ("Z-1" unresolvable);
    # the German Bauschutt synonym bridge still classifies -> BM-1, in force
    # at an EBV-era date => no hard veto.
    assert de_verdict2.hard is False
    assert de_verdict2.veraltet is False
    assert de_verdict2.class_ != "Z-1"


# ---------------------------------------------------------------------------
# DB path: seed persists the market tag, classify/veto filter on it
# ---------------------------------------------------------------------------


def test_seed_persists_market_tags(db_session) -> None:
    """The seed writes the corpus market tag onto both curated tables."""
    seed(db_session)
    regs = db_session.query(Regulation).all()
    by_ref = {(r.system, r.ref): r for r in regs}
    assert by_ref[("EBV", "EBV-2023")].market == "de"
    assert by_ref[("OEBRV", "OeBRV vor-EBV Z-Nomenklatur")].market == "at"
    classes = db_session.query(RegulationClass).all()
    assert len(classes) == len(SEED_CLASSES)
    assert all(c.market == "de" for c in classes if c.system == "EBV")
    assert all(c.market == "at" for c in classes if c.system == "OEBRV")


def test_db_backed_classify_filters_by_market(db_session) -> None:
    """The session path resolves rows per market exactly like the seed path."""
    seed(db_session)
    from_de = classify(
        "Entsorgung BM-0 gemäß Klassifizierung", EBV_ERA, session=db_session, market="de"
    )
    assert from_de.class_ == "BM-0"
    from_at = classify(
        "Entsorgung BM-0 gemäß Klassifizierung", EBV_ERA, session=db_session, market="at"
    )
    assert from_at.class_ is None and from_at.flagged is True

    from_at_z = classify(
        "Schüttgut Z 3 gemäß Klassifizierung", EBV_ERA, session=db_session, market="at"
    )
    assert from_at_z.class_ == "Z-3"
    from_de_z = classify(
        "Schüttgut Z 3 gemäß Klassifizierung", EBV_ERA, session=db_session, market="de"
    )
    assert from_de_z.class_ is None


def test_db_backed_veto_filters_by_market(db_session) -> None:
    """The DB-backed veto derives over the market's rows only."""
    seed(db_session)
    record = _Record("Abbruchmaterial Bauschutt Klasse Z-1 nach OeBRV")
    verdict_at = veto(record, EBV_ERA, session=db_session, market="at")
    assert verdict_at.hard is True
    assert verdict_at.class_ == "Z-1"
    verdict_de = veto(record, EBV_ERA, session=db_session, market="de")
    assert verdict_de.hard is False
    assert verdict_de.veraltet is False
    assert verdict_de.class_ != "Z-1"
