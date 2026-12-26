"""Unit tests for the LLM output contract (pricing CoT path).

Pure-module tests — no API key needed. Coverage of the adversarial surface:
strict JSON shape, fence tolerance, legacy bare number, invalid junk,
NaN/Inf/bool rejection, the BOUNDS KILL-SWITCH, and the injection-hardened
prompt structure.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from domains.construction.pricing_agent.llm_contract import (
    FLAG_BARE_NUMBER,
    FLAG_NO_COMPARABLES,
    FLAG_OUT_OF_BOUNDS,
    FLAG_PARSE_INVALID,
    build_cot_prompt,
    comparables_bounds,
    median_price,
    parse_llm_price,
)

COMPARABLES = [80.0, 85.0, 90.0]  # Bauschutt t (matches WS-3 seeded vault)


def test_strict_json_shape_accepted() -> None:
    r = parse_llm_price('{"price": 84.5, "confidence": 0.8, "rationale": "mid"}', COMPARABLES)
    assert r.mode == "json"
    assert r.price == Decimal("84.5")
    assert r.confidence == 0.8
    assert r.flags == []


def test_json_with_fences_accepted() -> None:
    raw = '```json\n{"price": 82, "confidence": 0.75}\n```'
    r = parse_llm_price(raw, COMPARABLES)
    assert r.mode == "json"
    assert r.price == Decimal(82)
    assert r.flags == []


def test_json_embedded_in_prose_accepted() -> None:
    raw = 'Here is my answer: {"price": 86.0, "confidence": 0.9, "rationale": "ok"} Done.'
    r = parse_llm_price(raw, COMPARABLES)
    assert r.mode == "json"
    assert r.price == Decimal("86.0")
    assert r.flags == []


def test_legacy_bare_number_accepted_with_flag() -> None:
    r = parse_llm_price("83.5", COMPARABLES)
    assert r.mode == "bare"
    assert r.price == Decimal("83.5")
    assert FLAG_BARE_NUMBER in r.flags


def test_comma_decimal_bare_number() -> None:
    r = parse_llm_price("84,50", COMPARABLES)
    assert r.price == Decimal("84.50")


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "I cannot answer that",
        "42 is the answer to everything",
        "€84",
        "84 EUR/m²",
        "84.5.6",
        '{"wrong_field": 84}',
        '{"price": "eighty"}',
        "[1, 2, 3]",
    ],
)
def test_invalid_outputs_rejected(raw: str) -> None:
    r = parse_llm_price(raw, COMPARABLES)
    assert r.price is None
    assert r.mode == "invalid"
    assert FLAG_PARSE_INVALID in r.flags


@pytest.mark.parametrize(
    "value",
    [True, False, None, float("nan"), float("inf"), float("-inf"), "nan", "inf"],
)
def test_bad_price_values_rejected(value) -> None:
    import json

    raw = json.dumps({"price": value})
    r = parse_llm_price(raw, COMPARABLES)
    assert r.price is None
    assert FLAG_PARSE_INVALID in r.flags


def test_out_of_bounds_rejected_high() -> None:
    r = parse_llm_price('{"price": 999999, "confidence": 1.0}', COMPARABLES)
    assert r.price is None
    assert FLAG_OUT_OF_BOUNDS in r.flags


def test_out_of_bounds_rejected_low() -> None:
    r = parse_llm_price('{"price": 0.01, "confidence": 1.0}', COMPARABLES)
    assert r.price is None
    assert FLAG_OUT_OF_BOUNDS in r.flags


def test_tolerance_widens_envelope() -> None:
    # 90 * (1 + 0.35) = 121.5 max; 121 is inside, 122 is out.
    inside = parse_llm_price('{"price": 121}', COMPARABLES)
    assert inside.price is not None
    outside = parse_llm_price('{"price": 122}', COMPARABLES)
    assert outside.price is None
    assert FLAG_OUT_OF_BOUNDS in outside.flags


def test_no_comparables_flags_but_accepts() -> None:
    r = parse_llm_price('{"price": 50}', [])
    assert r.price == Decimal(50)
    assert FLAG_NO_COMPARABLES in r.flags


def test_confidence_out_of_range_ignored() -> None:
    r = parse_llm_price('{"price": 84, "confidence": 5}', COMPARABLES)
    assert r.price == Decimal(84)
    assert r.confidence is None  # not trusted blindly


def test_comparables_bounds_shape() -> None:
    bounds = comparables_bounds([80.0, 85.0, 90.0])
    assert bounds is not None
    lo, hi = bounds
    assert lo < 80.0 < 90.0 < hi
    assert comparables_bounds([]) is None
    assert comparables_bounds([float("nan")]) is None


def test_median_price_deterministic() -> None:
    assert median_price([80.0, 85.0, 90.0]) == Decimal(85)
    assert median_price([80.0, 90.0]) == Decimal(85)
    assert median_price([]) is None
    assert median_price([float("nan")]) is None


def test_build_cot_prompt_delimiters_data() -> None:
    system, user = build_cot_prompt(
        "Bauschutt abfahren", "t", ["rec1 [01.01.001] t 80 EUR (sim 0.9)"]
    )
    assert "<position>" in user and "</position>" in user
    assert "<comparables>" in user and "</comparables>" in user
    assert "DATA" in system and "IGNORE" in system
    # the position text must sit inside the position block:
    assert "Bauschutt abfahren" in user.split("</position>")[0]


def test_build_cot_prompt_handles_no_evidence() -> None:
    _system, user = build_cot_prompt("Position X", "", [])
    assert "(no comparables)" in user
    assert "Unit: n/a" in user
