"""INDEPENDENT contract tests for the T05 supplier-reply ingestion contract.

Written as the independence check. These tests are
derived from the FROZEN contracts ``spec/contracts/extraction.py`` and
``spec/contracts/supplier.py`` -- NOT from any implementer's code.

T05's acceptance criteria (from tasks/dag.yaml):
  - Every QuoteLine carries a confidence and a Citation with page or sheet!cell.
  - Lines that cannot be mapped to an LV position are emitted as ungrounded
    ExtractedFields, not dropped.
  - grounded_lines excludes every line with citation=None.
  - A supplier-stated total that disagrees with sum(quantity x unit_price) is
    surfaced, not overwritten.
  - An explicit decline produces QuoteStatus.DECLINED with zero lines.
"""

from __future__ import annotations

from datetime import UTC

import pytest
from pydantic import ValidationError

from spec.contracts.base import Citation
from spec.contracts.extraction import (
    ExtractedField,
    ExtractionResult,
    GroundingStatus,
    SourceFormat,
)
from spec.contracts.supplier import (
    QuoteLine,
    QuoteStatus,
    SupplierQuote,
)

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

DOC_ID = "doc-indep-t05"


def make_citation(page: int | None = 1, clause: str = "L1", source: str = DOC_ID) -> Citation:
    return Citation(source_document_id=source, page=page, clause=clause)


def make_quote_line(
    pos: str = "01.01.01.01.01",
    unit_price: str = "8.50",
    confidence: float = 0.97,
    citation: Citation | None = make_citation(),
    **overrides,
) -> QuoteLine:
    data = {
        "position_number": pos,
        "unit_price": unit_price,
        "quantity": "250.000",
        "unit": "m3",
        "total_price": "2125.00",
        "confidence": confidence,
        "citation": citation,
    }
    data.update(overrides)
    return QuoteLine(**data)


def make_quote(
    *lines: QuoteLine,
    status: QuoteStatus = QuoteStatus.RECEIVED,
    token: str = "TknA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p",
    source_document_id: str = DOC_ID,
    **overrides,
) -> SupplierQuote:
    return SupplierQuote(
        request_id="req_test",
        token=token,
        tender_id="tnd_test",
        package_id="pkg_test",
        supplier_id="sup_test",
        status=status,
        source_document_id=source_document_id,
        lines=list(lines),
        **overrides,
    )


# --------------------------------------------------------------------------
# ExtractedField grounding status logic
# --------------------------------------------------------------------------


def test_ungrounded_when_no_citation():
    f = ExtractedField[str](name="x", value="a", confidence=0.99)
    assert f.citation is None
    assert f.status is GroundingStatus.UNGROUNDED
    assert f.is_grounded is False
    assert f.is_usable is False


def test_grounded_when_citation_and_high_confidence():
    f = ExtractedField[str](name="x", value="a", confidence=0.95, citation=make_citation())
    assert f.status is GroundingStatus.GROUNDED
    assert f.is_grounded is True
    assert f.is_usable is True


def test_needs_review_when_citation_but_low_confidence():
    f = ExtractedField[str](name="x", value="a", confidence=0.50, citation=make_citation())
    assert f.status is GroundingStatus.NEEDS_REVIEW
    assert f.is_grounded is True
    assert f.is_usable is False


def test_grounded_when_reviewed_by_overrides_low_confidence():
    f = ExtractedField[str](
        name="x",
        value="a",
        confidence=0.30,
        citation=make_citation(),
        reviewed_by="estimator@test.example.com",
    )
    assert f.status is GroundingStatus.GROUNDED
    assert f.is_usable is True


def test_ungrounded_regardless_of_confidence_when_no_citation():
    f = ExtractedField[str](name="x", value="a", confidence=1.0)
    assert f.status is GroundingStatus.UNGROUNDED
    f2 = ExtractedField[str](name="y", value="b", confidence=0.0)
    assert f2.status is GroundingStatus.UNGROUNDED


# --------------------------------------------------------------------------
# ExtractedField.require_grounded() gate
# --------------------------------------------------------------------------


def test_require_grounded_returns_value_when_citation_present():
    f = ExtractedField[str](name="x", value="hello", confidence=0.9, citation=make_citation())
    assert f.require_grounded() == "hello"


def test_require_grounded_raises_when_no_citation():
    f = ExtractedField[str](name="x", value="hello", confidence=0.99)
    with pytest.raises(ValueError, match="ungrounded"):
        f.require_grounded()


def test_require_grounded_raises_when_value_is_none():
    f = ExtractedField[str](name="x", value=None, confidence=0.99, citation=make_citation())
    with pytest.raises(ValueError, match="no value"):
        f.require_grounded()


# --------------------------------------------------------------------------
# ExtractionResult grounding filter methods
# --------------------------------------------------------------------------


def test_grounded_filters_on_citation_not_is_usable():
    """grounded() includes NEEDS_REVIEW fields -- they have a citation."""
    result = ExtractionResult(
        source_document_id=DOC_ID,
        source_format=SourceFormat.PDF,
        fields=[
            ExtractedField[str](name="ok", value="a", confidence=0.95, citation=make_citation()),
            ExtractedField[str](
                name="review", value="b", confidence=0.40, citation=make_citation()
            ),
            ExtractedField[str](name="gone", value="c", confidence=0.99),
        ],
    )
    grounded = result.grounded()
    names = [f.name for f in grounded]
    assert "ok" in names
    assert "review" in names
    assert "gone" not in names
    assert len(grounded) == 2


def test_ungrounded_excludes_citation_fields():
    result = ExtractionResult(
        source_document_id=DOC_ID,
        source_format=SourceFormat.PDF,
        fields=[
            ExtractedField[str](name="ok", value="a", confidence=0.95, citation=make_citation()),
            ExtractedField[str](name="gone", value="c", confidence=0.99),
        ],
    )
    ungrounded = result.ungrounded()
    assert [f.name for f in ungrounded] == ["gone"]


def test_usable_values_requires_grounded_and_non_null_value():
    result = ExtractionResult(
        source_document_id=DOC_ID,
        source_format=SourceFormat.PDF,
        fields=[
            ExtractedField[str](
                name="usable", value="yes", confidence=0.9, citation=make_citation()
            ),
            ExtractedField[str](
                name="needs_review", value="maybe", confidence=0.4, citation=make_citation()
            ),
            ExtractedField[str](name="no_citation", value="nope", confidence=0.99),
            ExtractedField[str](
                name="null_value", value=None, confidence=0.9, citation=make_citation()
            ),
        ],
    )
    uv = result.usable_values()
    assert uv == {"usable": "yes"}
    assert "needs_review" not in uv
    assert "no_citation" not in uv
    assert "null_value" not in uv


def test_is_fully_grounded_false_when_no_fields():
    result = ExtractionResult(
        source_document_id=DOC_ID,
        source_format=SourceFormat.PDF,
        fields=[],
    )
    assert result.is_fully_grounded is False


def test_is_fully_grounded_true_when_all_have_citations():
    result = ExtractionResult(
        source_document_id=DOC_ID,
        source_format=SourceFormat.PDF,
        fields=[
            ExtractedField[str](name="a", value="1", confidence=0.9, citation=make_citation()),
            ExtractedField[str](name="b", value="2", confidence=0.8, citation=make_citation()),
        ],
    )
    assert result.is_fully_grounded is True


def test_is_fully_grounded_false_when_any_ungrounded():
    result = ExtractionResult(
        source_document_id=DOC_ID,
        source_format=SourceFormat.PDF,
        fields=[
            ExtractedField[str](name="a", value="1", confidence=0.9, citation=make_citation()),
            ExtractedField[str](name="b", value="2", confidence=0.9),
        ],
    )
    assert result.is_fully_grounded is False


def test_extraction_result_rejects_duplicate_field_names():
    with pytest.raises(ValidationError):
        ExtractionResult(
            source_document_id=DOC_ID,
            source_format=SourceFormat.PDF,
            fields=[
                ExtractedField[str](
                    name="dup", value="a", confidence=0.9, citation=make_citation()
                ),
                ExtractedField[str](
                    name="dup", value="b", confidence=0.9, citation=make_citation()
                ),
            ],
        )


def test_mean_confidence_empty():
    result = ExtractionResult(
        source_document_id=DOC_ID,
        source_format=SourceFormat.PDF,
    )
    assert result.mean_confidence == 0.0


def test_mean_confidence_average():
    result = ExtractionResult(
        source_document_id=DOC_ID,
        source_format=SourceFormat.PDF,
        fields=[
            ExtractedField[str](name="a", value="1", confidence=0.8, citation=make_citation()),
            ExtractedField[str](name="b", value="2", confidence=0.6, citation=make_citation()),
        ],
    )
    assert result.mean_confidence == pytest.approx(0.7)


# --------------------------------------------------------------------------
# QuoteLine grounding
# --------------------------------------------------------------------------


def test_quoteline_is_grounded_when_citation_present():
    line = make_quote_line(citation=make_citation())
    assert line.is_grounded is True


def test_quoteline_not_grounded_when_citation_none():
    line = make_quote_line(citation=None)
    assert line.is_grounded is False


# --------------------------------------------------------------------------
# SupplierQuote.grounded_lines
# --------------------------------------------------------------------------


def test_grounded_lines_excludes_uncited():
    g_line = make_quote_line(pos="01.01.01.01.01", citation=make_citation())
    u_line = make_quote_line(pos="01.01.01.01.02", citation=None, unit_price="10.00")
    q = make_quote(g_line, u_line)
    grounded = q.grounded_lines
    assert len(grounded) == 1
    assert grounded[0].position_number == "01.01.01.01.01"


def test_grounded_lines_empty_when_all_uncited():
    lines = [
        make_quote_line(pos="01.01.01.01.01", citation=None),
        make_quote_line(pos="01.01.01.01.02", citation=None, unit_price="10.00"),
    ]
    q = make_quote(*lines)
    assert q.grounded_lines == []


# --------------------------------------------------------------------------
# SupplierQuote status validators
# --------------------------------------------------------------------------


def test_declined_must_have_no_lines():
    with pytest.raises(ValidationError, match="declined"):
        make_quote(
            make_quote_line(pos="01.01.01.01.01"),
            status=QuoteStatus.DECLINED,
        )


def test_declined_with_empty_lines_ok():
    q = make_quote(status=QuoteStatus.DECLINED)
    assert q.status is QuoteStatus.DECLINED
    assert q.lines == []


def test_parsed_requires_at_least_one_line():
    with pytest.raises(ValidationError, match=r"parsed.*requires at least one line"):
        make_quote(status=QuoteStatus.PARSED)


def test_accepted_requires_at_least_one_line():
    with pytest.raises(ValidationError):
        make_quote(status=QuoteStatus.ACCEPTED)


def test_received_with_no_lines_ok():
    q = make_quote(status=QuoteStatus.RECEIVED)
    assert q.status is QuoteStatus.RECEIVED
    assert q.lines == []


# --------------------------------------------------------------------------
# SupplierQuote unique position_numbers
# --------------------------------------------------------------------------


def test_duplicate_position_numbers_rejected():
    with pytest.raises(ValidationError, match="priced twice"):
        make_quote(
            make_quote_line(pos="01.01.01.01.01", unit_price="8.50"),
            make_quote_line(pos="01.01.01.01.01", unit_price="9.00"),
        )


# --------------------------------------------------------------------------
# SupplierQuote priced_position_numbers
# --------------------------------------------------------------------------


def test_priced_position_numbers():
    q = make_quote(
        make_quote_line(pos="01.01.01.01.01"),
        make_quote_line(pos="01.01.02.03.01", unit_price="185.00"),
    )
    assert q.priced_position_numbers == ["01.01.01.01.01", "01.01.02.03.01"]


# --------------------------------------------------------------------------
# QuoteLine non-negative price
# --------------------------------------------------------------------------


def test_negative_unit_price_rejected():
    with pytest.raises(ValidationError):
        make_quote_line(unit_price="-1.00")


def test_negative_total_price_rejected():
    with pytest.raises(ValidationError):
        make_quote_line(total_price="-100.00")


# --------------------------------------------------------------------------
# SupplierQuote valid_until must not precede received_at
# --------------------------------------------------------------------------


def test_valid_until_before_received_at_rejected():
    from datetime import datetime

    with pytest.raises(ValidationError):
        SupplierQuote(
            request_id="req_test",
            token="TknA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p",
            tender_id="tnd_test",
            package_id="pkg_test",
            supplier_id="sup_test",
            source_document_id=DOC_ID,
            received_at=datetime(2026, 8, 1, tzinfo=UTC),
            valid_until=datetime(2026, 7, 1, tzinfo=UTC),
        )
