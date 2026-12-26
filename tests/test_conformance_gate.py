"""Regression tests for the deterministic standard-text conformance gate (P2).

These tests never touch STLB-Bau (proprietary). They exercise only the
Austrian LB corpus shipped under datasets/onlv_samples/public/lb_libraries/.
"""

from __future__ import annotations

import pytest

from domains.construction.trust.conformance import (
    ConformanceVerdict,
    classify_text,
    flag_nonconforming,
    get_default_corpus,
)
from spec.contracts.tender import ItemType, Position, StructuredTender


@pytest.fixture(scope="module")
def corpus():
    return get_default_corpus()


def test_corpus_loaded_standard_texts(corpus):
    # The Austrian LB corpus must contain a meaningful number of texts.
    assert corpus.source_count > 1000
    assert corpus.raw_samples  # at least some raw samples retained


def test_real_standard_text_is_low_risk(corpus):
    """A genuine library Kurztext classifies as LOW_RISK (exact match)."""
    sample = corpus.sample_kurztext()
    verdict = classify_text(sample, corpus=corpus)
    assert isinstance(verdict, ConformanceVerdict)
    assert verdict.verdict == "LOW_RISK"
    assert "exact" in verdict.reason


def test_mutated_standard_text_is_flagged(corpus):
    """Inserting a clause into a library text must FLAG it."""
    sample = corpus.sample_kurztext()
    mutated = sample + " mit besonderer Nachprüfung der Nachunternehmerleistungen"
    verdict = classify_text(mutated, corpus=corpus)
    assert verdict.verdict == "FLAG"


def test_foreign_garbage_text_is_flagged(corpus):
    """Unrelated foreign text must FLAG (no near-exact library match)."""
    verdict = classify_text(
        "The quick brown fox jumps over the lazy dog while eating pizza",
        corpus=corpus,
    )
    assert verdict.verdict == "FLAG"


def test_flag_nonconforming_over_synthetic_tender(corpus):
    """flag_nonconforming returns exactly the expected flags."""
    std = corpus.sample_kurztext()
    mutated = std + " zusätzlich mit Sonderkontrolle der Ausführung"

    std_pos = Position(
        hauptgruppe="01",
        obergruppe="01",
        leistungsgruppe="01",
        unterleistungsgruppe="01",
        ordinal="01",
        kurztext=std,
        quantity="1.000",
        unit="STK",
    )
    junk_pos = Position(
        hauptgruppe="01",
        obergruppe="01",
        leistungsgruppe="01",
        unterleistungsgruppe="01",
        ordinal="02",
        kurztext="Completely unrelated bogus text about cats and dogs",
        quantity="2.000",
        unit="STK",
    )
    mutated_pos = Position(
        hauptgruppe="01",
        obergruppe="01",
        leistungsgruppe="01",
        unterleistungsgruppe="01",
        ordinal="03",
        kurztext="Abweichende Formulierung dieser Position",
        langtext=mutated,
        quantity="3.000",
        unit="STK",
    )
    z_pos = Position(
        hauptgruppe="01",
        obergruppe="01",
        leistungsgruppe="01",
        unterleistungsgruppe="01",
        ordinal="04",
        kurztext="Freie Formulierung der Beschreibung",
        langtext="Völlig frei formulierte Z-Position ohne LB-Bezug",
        quantity="1.000",
        unit="STK",
        item_type=ItemType.GRUNDPOSITION,
        is_z_position=True,
    )

    tender = StructuredTender(
        title="Synthetic test LV",
        source_document_id="test-001",
        positions=[std_pos, junk_pos, mutated_pos, z_pos],
    )

    flags = flag_nonconforming(tender, corpus=corpus)
    flagged_paths = {f.position_path for f in flags}
    # std_pos matches the library -> not flagged. The other three are flagged.
    assert std_pos.position_number not in flagged_paths
    assert junk_pos.position_number in flagged_paths
    assert mutated_pos.position_number in flagged_paths
    assert z_pos.position_number in flagged_paths
    assert len(flags) == 3
    # Each flag carries a snippet of the offending kurztext.
    for f in flags:
        assert f.kurztext_snippet
