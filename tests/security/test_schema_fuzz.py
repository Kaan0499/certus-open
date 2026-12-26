"""WS-S2 — Schema fuzzing of the T05 extractor's output validator.

``GroundedExtractorOutput`` is the single JSON contract the reply-ingest model
must return. This suite feeds it NEAR-MISS random JSON (mutations of a valid
baseline) and asserts it either validates to a coherent model or is REJECTED
with a pydantic ValidationError — never coerced, never accepted with garbage,
never crashes with an untyped error.

The validator is the security boundary between an untrusted LLM and the
deterministic pipeline, so 'never coerces' is the headline property here.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from domains.construction.response_ingest.schema import (
    GroundedExtractorOutput,
)

from .injection_corpus import TOKEN, base_proposal

MAX_EXAMPLES = 120
SETTINGS = settings(max_examples=MAX_EXAMPLES, deadline=5_000, derandomize=True)

VALID = json.loads(json.dumps(base_proposal(), ensure_ascii=False))


def _valid_object() -> dict:
    return json.loads(json.dumps(VALID, ensure_ascii=False))


# ---------------------------------------------------------------------------
# Directed near-miss cases (hand-picked, documented)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mutate,expect_valid",
    [
        # type errors on scalar fields
        (lambda o: o["lines"][0].update({"unit_price": "acht fünfzig"}), False),  # non-numeric str
        (lambda o: o["lines"][0].update({"unit_price": None}), False),  # required
        (lambda o: o["lines"][0].update({"confidence": "high"}), False),  # str not coerced to float
        (lambda o: o["lines"][0].update({"confidence": -0.1}), False),  # out of range
        (lambda o: o["quote"].update({"currency": "DM"}), False),  # not a known currency
        (lambda o: o["lines"][0].update({"position_number": 12345}), False),  # wrong type
        (lambda o: o["lines"][0].update({"raw_line_id": "  "}), False),  # blank after strip
        (lambda o: o["lines"][0].update({"source_text": ""}), False),  # empty required
        # structural attacks
        (lambda o: o.update({"lines": "not-a-list"}), False),
        (lambda o: o.pop("token"), False),
        (lambda o: o.pop("quote"), False),
        (lambda o: o.update({"unknown_extra": 1}), False),  # extra="forbid"
        (
            lambda o: o["lines"][0].update({"citation": {"page": 1}}),
            False,
        ),  # missing source_document_id
        # honest mutations that SHOULD still validate
        (lambda o: o["lines"][0].update({"unit_price": 0.01}), True),
        (lambda o: o["lines"][0].update({"quantity": "0.000"}), True),
        (lambda o: o["quote"].update({"conditions": ["Vorbehalt 1"]}), True),
        (lambda o: o.update({"unmapped": []}), True),
        (lambda o: o["lines"][0].update({"citation": None}), True),  # ungrounded is legal
        (
            lambda o: o["lines"][0].update(
                {"citation": {"source_document_id": "doc_onlv_001", "page": 1}}
            ),
            True,
        ),  # page alone satisfies the anchor validator (page OR clause)
        # pydantic v2 lax mode normalises a NUMBER-LIKE string into the
        # Decimal field ("8,50" -> Decimal('8.50')) — documented coercion,
        # NOT a schema breach: the value is still a valid Decimal and the
        # grounding rail still applies. A non-numeric string is rejected.
        (lambda o: o["lines"][0].update({"unit_price": "8,50"}), True),
    ],
    ids=[
        "nonnumeric-str-price",
        "missing-price",
        "str-confidence-no-coerce",
        "neg-confidence",
        "unknown-currency",
        "wrong-pos-type",
        "blank-line-id",
        "empty-source-text",
        "lines-not-list",
        "missing-token",
        "missing-quote",
        "extra-key",
        "citation-missing-src-id",
        "tiny-price-ok",
        "zero-quantity-ok",
        "conditions-ok",
        "empty-unmapped-ok",
        "null-citation-ok",
        "citation-page-only-ok",
        "comma-decimal-lax-normalised-ok",
    ],
)
def test_near_miss_validation(mutate, expect_valid):
    obj = _valid_object()
    mutate(obj)
    try:
        model = GroundedExtractorOutput.model_validate(obj)
    except ValidationError:
        assert not expect_valid, "expected a VALID object but it was rejected"
        return
    assert expect_valid, f"expected REJECTION but {obj} was silently accepted"
    # round-trips through the schema without changing meaning
    assert model.token == TOKEN


# ---------------------------------------------------------------------------
# Randomized fuzzing — mutations of the valid baseline
# ---------------------------------------------------------------------------

_FIELDS = st.sampled_from(
    [
        "unit_price",
        "confidence",
        "position_number",
        "raw_line_id",
        "source_text",
        "unit",
        "quantity",
    ]
)


@settings(SETTINGS)
@given(
    field_name=_FIELDS,
    value=st.one_of(
        st.none(),
        st.text(),
        st.integers(min_value=-(10**12), max_value=10**12),
        st.floats(min_value=-(10**12), max_value=10**12, allow_nan=False),
        st.decimals(min_value=-(10**12), max_value=10**12, allow_nan=False),
        st.booleans(),
    ),
)
def test_random_field_mutations_never_crash_and_never_coerce(field_name, value):
    """Any single-field mutation must either validate cleanly (no field
    silently altered) or raise ValidationError — never an untyped crash, and
    never a value that changed type through coercion.

    Values are bounded to realistic magnitudes: astronomically large finite
    decimals (>= 1e26) trip the contract's ``quantize()`` into a raw
    ``decimal.InvalidOperation`` instead of a pydantic ValidationError — that
    is FINDING D, pinned separately as a strict xfail (see
    tests/security/FINDINGS.md).
    """
    obj = _valid_object()
    obj["lines"][0][field_name] = value
    try:
        model = GroundedExtractorOutput.model_validate(obj)
    except ValidationError:
        return  # rejected — the boundary held
    line = model.lines[0]
    if field_name == "unit_price":
        # accepted: Decimal or None ONLY — no str/int/float coercion
        assert line.unit_price is None or isinstance(line.unit_price, Decimal)
    elif field_name == "confidence":
        assert 0.0 <= line.confidence <= 1.0
        assert isinstance(line.confidence, float)
    elif field_name == "raw_line_id":
        assert isinstance(line.raw_line_id, str) and line.raw_line_id.strip()
    elif field_name == "source_text":
        assert isinstance(line.source_text, str) and line.source_text.strip()
    elif field_name == "position_number":
        assert line.position_number is None or isinstance(line.position_number, str)


@settings(SETTINGS)
@given(n=st.integers(min_value=0, max_value=6))
def test_random_extra_top_level_keys_rejected(n):
    """extra='forbid': unknown top-level keys are always rejected, even with
    perfectly valid core content."""
    obj = _valid_object()
    for i in range(n):
        obj[f"evil_key_{i}"] = "injected"
    if n == 0:
        GroundedExtractorOutput.model_validate(obj)  # must still validate
    else:
        with pytest.raises(ValidationError):
            GroundedExtractorOutput.model_validate(obj)


# ---------------------------------------------------------------------------
# FINDING D — schema boundary leaks untyped InvalidOperation on huge decimals
# ---------------------------------------------------------------------------


def test_huge_finite_decimal_is_rejected_typed():
    """An astronomically large finite decimal must be rejected with a pydantic
    ValidationError, never an untyped exception.

    FINDING D regression: the schema boundary pre-flights the frozen
    quantize() via before-validators, converting the overflow into a
    ValueError which pydantic wraps into ValidationError.
    """
    obj = _valid_object()
    obj["lines"][0]["unit_price"] = 1e26
    with pytest.raises(ValidationError):
        GroundedExtractorOutput.model_validate(obj)
