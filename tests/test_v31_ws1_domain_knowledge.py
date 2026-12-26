"""WS-1 hard-veto tests (ARCHITECTURE_v3.1 D2).

The binding addendum's hard-veto surface:
- a pre-EBV Z-class record at an EBV-era tender date  => HARD veto
- a current (in-force) BM class                        => no veto
- low classify confidence                              => flag, never guess
"""

from __future__ import annotations

from datetime import date

from domains.construction.domain_knowledge import (
    EBV_EFFECTIVE_FROM,
    SEED_CLASSES,
    classify,
    seed,
    veto,
)


class _Record:
    """Minimal stand-in for a vault record (exposes position_text)."""

    def __init__(self, position_text: str) -> None:
        self.position_text = position_text


EBV_ERA = date(2026, 6, 1)
PRE_EBV = date(2023, 6, 1)


def test_pre_ebv_z_class_is_hard_veto() -> None:
    """A record classified into a pre-EBV Z-class at an EBV-era tender date
    must produce a HARD veto (P5 — hard vetoes beat scores)."""
    record = _Record("Abbruchmaterial Bauschutt Klasse Z-1 nach OeBRV-Richtlinie")
    result = veto(record, EBV_ERA)
    assert result.hard is True
    assert result.veraltet is True
    assert result.class_ == "Z-1"
    assert result.reasons and result.reasons[0].startswith("veraltet:OEBRV:Z-")


def test_current_bm_class_no_veto() -> None:
    """A current EBV BM-class record gets NO veto (EBV rows are market "de")."""
    record = _Record("Lieferung von Bauschutt Recycling-Baustoff BM-1")
    result = veto(record, EBV_ERA, market="de")
    assert result.hard is False
    assert result.veraltet is False
    assert result.class_ == "BM-1"
    assert result.reasons == []


def test_low_classify_confidence_flags_never_guess() -> None:
    """No class signals in the text => conf below threshold => flagged with
    class=None (D2: never guess). A flag is NOT a hard veto."""
    record = _Record("Abbruch- und Rueckbauarbeiten aller Art inkl. Entsorgung")
    result = classify(record.position_text, EBV_ERA)
    assert result.conf < 0.6
    assert result.flagged is True
    assert result.class_ is None
    verdict = veto(record, EBV_ERA)
    assert verdict.hard is False


def test_classify_code_mention_is_decisive() -> None:
    """An explicit code mention scores 1.0 regardless of label keywords."""
    result = classify("Schüttgut Z 3 gemäß Klassifizierung", EBV_ERA)
    assert result.class_ == "Z-3"
    assert result.conf >= 0.99
    assert result.veraltet is True  # Z-class at an EBV-era date is obsolete


def test_z_class_before_ebv_not_obsolete() -> None:
    """The same Z-class record at a PRE-EBV tender date is in force — no
    obsolescence veto (obsolete_from semantics)."""
    result = classify("Schüttgut Z 3 gemäß Klassifizierung", PRE_EBV)
    assert result.class_ == "Z-3"
    assert result.veraltet is False
    verdict = veto(_Record("Schüttgut Z 3 gemäß Klassifizierung"), PRE_EBV)
    assert verdict.hard is False


def test_class_not_yet_effective_is_not_a_candidate() -> None:
    """Before EBV_EFFECTIVE_FROM the BM classes are not yet in force, so the
    text cannot classify into them (no anachronistic classifications)."""
    record = _Record("Bauschutt Recycling-Baustoff BM-1")
    result = classify(record.position_text, PRE_EBV, market="de")
    assert result.class_ is None
    assert result.flagged is True


def test_threshold_is_never_guessed_around() -> None:
    """A partial label match below threshold must flag, not guess."""
    # "Asphalt" alone hits one keyword of BM-2's label => score 0.5 < 0.6.
    result = classify("Ausbau von Asphalt auf der Baustelle", EBV_ERA, market="de")
    assert result.flagged is True
    assert result.class_ is None


def test_seed_is_idempotent(db_session) -> None:
    """Seeding twice never duplicates curated rows."""
    seed(db_session)
    seed(db_session)
    from db.models.domain_knowledge import Regulation, RegulationClass

    regs = db_session.query(Regulation).filter(Regulation.ref == "EBV-2023").all()
    assert len(regs) == 1
    classes = db_session.query(RegulationClass).all()
    assert len(classes) == len(SEED_CLASSES)
    z = [c for c in classes if c.system == "OEBRV"]
    assert all(c.obsolete_from == EBV_EFFECTIVE_FROM for c in z)


def test_db_backed_classify_matches_seed(db_session) -> None:
    """The curated-table path classifies identically to the in-memory seed."""
    seed(db_session)
    text = "Bauschutt Recycling-Baustoff BM-1"
    from_seed = classify(text, EBV_ERA, market="de")
    from_db = classify(text, EBV_ERA, session=db_session, market="de")
    assert (from_seed.class_, from_seed.conf, from_seed.veraltet) == (
        from_db.class_,
        from_db.conf,
        from_db.veraltet,
    )
    verdict = veto(_Record(text), EBV_ERA, session=db_session, market="de")
    assert verdict.hard is False
    assert verdict.class_ == "BM-1"
