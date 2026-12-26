#!/usr/bin/env python3
"""calibrate_engine.py - D11 engine calibration CLI (report-only by default).

Reads the pricing_events trail (ARCHITECTURE_v3.1 D11) and prints a JSON
calibration report: observed per-org (or all-orgs) stats plus the ADVISORY
recommendation for CERTUS_PRICING_THRESHOLD / CERTUS_PRICING_CONFIRM_N.

    python scripts/calibrate_engine.py                  # all orgs, report only
    python scripts/calibrate_engine.py --org <uuid>     # one org, report only
    python scripts/calibrate_engine.py --apply          # attempt to persist

--apply: the ONLY persistence mechanism for config today is the feature_flags
table (migration 0005), and flags are BOOLEANS ONLY ("anything fancier is
configuration, not a flag" - core/flags.py). A float threshold and an int
confirm-count do not fit that mechanism, so --apply does NOT write anything:
it prints the exact env exports an operator would set and exits 0 with a
clear note. This is the documented fallback path, deliberately explicit - a
calibration recommendation is an operator decision, never a silent write.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _report_payload(session: Any, org_id: str | None) -> dict[str, Any]:
    """Build the JSON-serialisable report (same shape as the API endpoint)."""
    from domains.construction.pricing_agent.calibration import calibration_report
    from domains.construction.pricing_agent.decision import CONFIRM_COUNT_N
    from domains.construction.pricing_agent.scorer import SCORE_THRESHOLD, W_RECENCY, W_SIM

    report = calibration_report(session, org_id)
    rec = report.recommendation
    payload: dict[str, Any] = {
        "status": report.status,
        "org_id": org_id,
        "stats": {
            "total_suggestions": report.stats.total_suggestions,
            "accepts": report.stats.accepts,
            "edits": report.stats.edits,
            "flags": report.stats.flags,
            "sample_size": report.stats.sample_size,
            "accept_rate": report.stats.accept_rate,
            "edit_rate": report.stats.edit_rate,
            "flag_rate": report.stats.flag_rate,
            "mean_confidence_accepted": report.stats.mean_confidence_accepted,
            "mean_confidence_edited": report.stats.mean_confidence_edited,
            "p25_confidence_accepted": report.stats.p25_confidence_accepted,
            "p75_confidence_edited": report.stats.p75_confidence_edited,
            "mean_price_deviation": report.stats.mean_price_deviation,
        },
        "recommendation": (
            {
                "threshold": rec.threshold,
                "confirm_count_n": rec.confirm_count_n,
                "rationale": rec.rationale,
            }
            if rec is not None
            else None
        ),
        "constants_in_effect": {
            "threshold": SCORE_THRESHOLD,
            "w_sim": W_SIM,
            "w_recency": W_RECENCY,
            "confirm_count_n": CONFIRM_COUNT_N,
        },
        "env_exports": _env_exports(rec),
    }
    return payload


def _env_exports(recommendation: Any) -> dict[str, str]:
    """The exact env lines that would put the recommendation into effect."""
    if recommendation is None:
        return {}
    exports: dict[str, str] = {"CERTUS_PRICING_THRESHOLD": str(recommendation.threshold)}
    if recommendation.confirm_count_n is not None:
        exports["CERTUS_PRICING_CONFIRM_N"] = str(recommendation.confirm_count_n)
    return exports


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org", default=None, help="org uuid (default: all orgs)")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="attempt to persist the recommendation (see note: prints env exports)",
    )
    args = parser.parse_args()

    sys.path.insert(0, str(ROOT))
    from core.persistence.config import session_factory

    factory = session_factory(
        os.environ.get("DATABASE_URL")
        or os.environ.get("CERTUS_DATABASE_URL")
        or "postgresql+psycopg://certus@localhost:5433/certus"
    )
    session = factory()
    try:
        payload = _report_payload(session, args.org)
    finally:
        session.close()

    print(json.dumps(payload, indent=2, sort_keys=True))
    if args.apply:
        print(
            "\n--apply: no numeric config store exists. The feature_flags table "
            "(migration 0005)\nholds BOOLEANS only (core/flags.py: 'anything "
            "fancier is configuration'), so the\nrecommendation cannot be "
            "persisted there. Apply the env exports above in the engine's\n"
            "environment (deployment env, .env, or your shell profile) and "
            "restart the backend.\nNothing was written."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
