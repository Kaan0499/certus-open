"""T02 real-world validation: LG→Trade mapping against the REAL LB code sets.

Primary validation per the correction wave: the old packager hardcoded a
sequential 01–21 LG→Trade map that was correct on exactly 1 of 21 codes
(only LG 11 Estrich matched the real LB-HB-023-2021 library). Ground truth:

- datasets/lb_libraries/lg_to_trade_map.json  (code to trade mapping)

These tests cross-check the embedded maps in packager.py against the
machine-readable ground truth, then classify real-code positions end-to-end.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from domains.construction.packaging import TradeClassifier
from domains.construction.packaging.packager import (
    _ADMIN_LB_HB,
    _ADMIN_LB_HT,
    _LB_HB_LG_MAP,
    _LB_HT_LG_MAP,
)
from spec.contracts.packaging import Trade
from spec.contracts.tender import ItemType, Position

DATA = Path(__file__).resolve().parent.parent / "datasets" / "lb_libraries" / "lg_to_trade_map.json"


def _load_json() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _trade(s: str) -> Trade:
    """Parse the JSON's 'Trade.ABBRUCH' notation into the enum."""
    return Trade[s.split(".", 1)[1]]


def _pos(*, lg: str, lb: str | None, kurztext: str = "irgendwas") -> Position:
    return Position(
        hauptgruppe="00",
        obergruppe="00",
        leistungsgruppe=lg,
        unterleistungsgruppe="01",
        ordinal="01",
        kurztext=kurztext,
        quantity=Decimal("1.000"),
        unit="m3",
        item_type=ItemType.GRUNDPOSITION,
        lb_reference=lb,
    )


# ---------------------------------------------------------------------------
# 1. Embedded maps agree with the real JSON ground truth
# ---------------------------------------------------------------------------


def test_lb_hb_embedded_map_matches_real_json():
    """Every non-administrative real LB-HB code maps to the verified trade;
    administrative codes are deliberately absent (they are not a Gewerk)."""
    data = _load_json()
    real = data["lg_map"]
    for code, entry in real.items():
        if entry["trade"] is None:
            assert code in _ADMIN_LB_HB, f"admin code {code} missing from _ADMIN_LB_HB"
            assert code not in _LB_HB_LG_MAP, (
                f"administrative code {code} must not be mapped to a trade"
            )
        else:
            assert _LB_HB_LG_MAP[code] == _trade(entry["trade"]), (
                f"LB-HB code {code} mismatches the real map"
            )


def test_lb_ht_embedded_map_matches_real_json():
    """The LB-HT map matches the real LB-HT-014-2021 extraction."""
    data = _load_json()
    real = data["lg_map_lb_ht"]
    for code, entry in real.items():
        if entry["trade"] is None:
            assert code in _ADMIN_LB_HT, f"admin code {code} missing from _ADMIN_LB_HT"
            assert code not in _LB_HT_LG_MAP
        else:
            assert _LB_HT_LG_MAP[code] == _trade(entry["trade"]), (
                f"LB-HT code {code} mismatches the real map"
            )


def test_gap_codes_05_and_17_absent_from_lb_hb():
    """Codes 05 and 17 do not exist in the real LB-HB library (confirmed
    gaps) — the old map invented meanings for them; they must be absent."""
    assert "05" not in _LB_HB_LG_MAP
    assert "17" not in _LB_HB_LG_MAP


# ---------------------------------------------------------------------------
# 2. End-to-end classification of REAL codes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code,expected",
    sorted(
        (code, _trade(entry["trade"]))
        for code, entry in _load_json()["lg_map"].items()
        if entry["trade"] is not None
    ),
)
def test_lb_hb_real_code_classifies(code, expected):
    classifier = TradeClassifier()
    pos = _pos(lg=code, lb="LB-HB 023-2021")
    trade, conf, rationale = classifier.classify(pos)
    assert trade == expected, f"LB-HB code {code}: got {trade}, want {expected}"
    assert conf == 1.0
    assert f"LG code {code}" in rationale


@pytest.mark.parametrize(
    "code,expected",
    sorted(
        (code, _trade(entry["trade"]))
        for code, entry in _load_json()["lg_map_lb_ht"].items()
        if entry["trade"] is not None
    ),
)
def test_lb_ht_real_code_classifies(code, expected):
    classifier = TradeClassifier()
    pos = _pos(lg=code, lb="LB-HT 014-2021")
    trade, conf, _rationale = classifier.classify(pos)
    assert trade == expected, f"LB-HT code {code}: got {trade}, want {expected}"
    assert conf == 1.0


# ---------------------------------------------------------------------------
# 3. Library awareness: same code, different library, different trade
# ---------------------------------------------------------------------------


def test_same_code_means_different_trade_per_library():
    """Code 11 is Estrich in LB-HB but Beleuchtung (Elektro) in LB-HT."""
    classifier = TradeClassifier()
    hb = _pos(lg="11", lb="LB-HB 023-2021")
    ht = _pos(lg="11", lb="LB-HT 014-2021")
    assert classifier.classify(hb)[0] == Trade.ESTRICH
    assert classifier.classify(ht)[0] == Trade.ELEKTRO


def test_code_15_is_not_elektro_in_lb_hb():
    """The old map assigned ELEKTRO to code 15. Real LB-HB 15 is
    'Schlitze, Durchbrüche, Sägen u.Bohren' — a cross-trade auxiliary
    service, deliberately administrative (not mapped to any trade)."""
    classifier = TradeClassifier()
    trade, _, _ = classifier.classify(_pos(lg="15", lb="LB-HB 023-2021", kurztext="irgendwas"))
    assert trade is None  # no code match, no keyword match


def test_codes_15_19_are_not_haustechnik_in_lb_hb():
    """The old map assigned ELEKTRO/HEIZUNG/LUEFTUNG/SANITAER/AUFZUG to
    LB-HB codes 15–19. In the real LB-HB-023-2021 library those codes are
    administrative (Schlitze/Fertigteile/Winterbau/Baureinigung) — and the
    five Haustechnik trades live entirely in LB-HT. Neither library maps a
    random Haustechnik trade onto them."""
    classifier = TradeClassifier()
    for code in ("15", "16", "18", "19"):
        trade, _, _ = classifier.classify(_pos(lg=code, lb="LB-HB 023-2021", kurztext="irgendwas"))
        assert trade is None, f"code {code} must not be code-mapped in LB-HB"


# ---------------------------------------------------------------------------
# 4. LB-VI: paid FSV dataset — codes are NEVER guessed
# ---------------------------------------------------------------------------


def test_lb_vi_code_is_never_guessed():
    """LB-VI's code table is a paid FSV dataset, not publicly verifiable.
    A position tagged LB-VI must fall back to keywords only and flag it —
    even a code that would be meaningful in LB-HT (e.g. 96 = AUFZUG)."""
    classifier = TradeClassifier()
    trade, _conf, rationale = classifier.classify(
        _pos(lg="96", lb="LB-VI 6", kurztext="xyzzy flurbo")
    )
    assert trade is None
    assert "LB-VI" in rationale
    assert "keyword fallback only" in rationale


def test_lb_vi_keyword_fallback_still_works():
    classifier = TradeClassifier()
    trade, conf, _rationale = classifier.classify(
        _pos(lg="96", lb="LB-VI 6", kurztext="Erdarbeiten im Aushub")
    )
    assert trade == Trade.ERDBAU
    assert conf < 1.0


# ---------------------------------------------------------------------------
# 5. Administrative codes never become a package trade
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", sorted(_ADMIN_LB_HB))
def test_lb_hb_administrative_code_not_code_mapped(code):
    classifier = TradeClassifier()
    trade, conf, _rationale = classifier.classify(
        _pos(lg=code, lb="LB-HB 023-2021", kurztext="xyzzy flurbo")
    )
    assert trade is None
    assert conf < 1.0
