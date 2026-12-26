"""Tests for the unified trust / flag report (P5) and the P3 grounding guarantee.

Verifies:
  * a contingent position is FLAGGED with a CONTINGENT reason (P1);
  * a non-conforming (deviating) position is FLAGGED with NON_CONFORMING (P2);
  * a position with a standard-library text is AUTO_PRICED (the accept case);
  * an UNGROUNDED position is ALWAYS FLAGGED (never silently auto-priced) — P3.
"""

from __future__ import annotations

from dataclasses import dataclass

from domains.construction.trust.conformance import get_default_corpus
from domains.construction.trust.flag_report import (
    PositionTrust,
    build_flag_report,
)


@dataclass
class FakePos:
    kurztext: str
    hauptgruppe: str = "00"
    obergruppe: str = "00"
    leistungsgruppe: str = "01"
    unterleistungsgruppe: str = "01"
    ordinal: str = "01"
    index: str = ""
    langtext: str = ""


@dataclass
class FakeTender:
    positions: list
    source_document_id: str = "test"


def _standard_text() -> str:
    # A real short standard Kurztext from the Austrian LB corpus -> LOW_RISK.
    return get_default_corpus().sample_kurztext()


def _report(positions, **kw):
    tender = FakeTender(positions=positions)
    return build_flag_report(tender, **kw)


def test_auto_priced_for_standard_text():
    rep = _report([FakePos(kurztext=_standard_text())], assess_grounding=False)
    assert rep.total == 1
    assert rep.auto_priced == 1
    assert rep.positions[0].trust is PositionTrust.AUTO_PRICED


def test_contingent_flagged():
    rep = _report(
        [FakePos(kurztext="Zulage für Messungen sofern ein Nachweis erbracht wird")],
        assess_grounding=False,
    )
    assert rep.flagged == 1
    assert "CONTINGENT" in rep.positions[0].reasons[0]


def test_nonconforming_flagged():
    rep = _report(
        [FakePos(kurztext="Completely unrelated English gibberish qrkz-9921")],
        assess_grounding=False,
    )
    assert rep.flagged == 1
    assert "NON_CONFORMING" in rep.positions[0].reasons[0]


def test_ungrounded_always_flagged():
    """P3: an ungrounded position must never be silently auto-priced."""
    rep = _report(
        [FakePos(kurztext=_standard_text())],
        assess_grounding=True,
        grounded_paths=set(),  # no position received a priced-reply grounding
    )
    assert rep.flagged == 1
    assert any("UNGROUNDED" in r for r in rep.positions[0].reasons)


def test_grounded_position_not_flagged_for_grounding():
    from domains.construction.trust.flag_report import build_path

    pos = FakePos(kurztext=_standard_text())
    path = build_path(pos)
    rep = _report(
        [pos],
        assess_grounding=True,
        grounded_paths={path},  # this one IS grounded
    )
    assert "UNGROUNDED" not in " ".join(rep.positions[0].reasons)
